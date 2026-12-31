from __future__ import annotations
from datetime import timedelta
import secrets

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    RateLimitError,
    ServiceUnavailableError,
    UnauthorizedError,
)
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    generate_otp_code,
    hash_password,
    hash_secret_value,
    utc_now,
    verify_password,
    verify_secret_value,
)
from app.models.user import Follow, OTPCode, RefreshToken, User, UserSettings
from app.models.video import CommentLike, Video, VideoComment, VideoLike
from app.modules.chat_realtime.models import DmConversation, DmMessage, LiveChatMessage
from app.modules.notifications_fcm.models import DevicePushToken, PushNotification
from app.modules.wallet_gifts.models import PayoutRequest
from app.schemas.auth import (
    ChangePasswordRequest,
    EmailOtpSendRequest,
    EmailOtpVerifyRequest,
    GoogleSignInRequest,
    LoginRequest,
    OtpDispatchResponse,
    PasswordResetRequest,
    PhoneOtpSendRequest,
    PhoneOtpVerifyRequest,
    RegisterRequest,
    TokenResponse,
)
from app.services.email_service import email_service
from app.services.feed_service import feed_service
from app.services.google_auth import verify_google_id_token
from app.services.profile_service import profile_service
from app.services.settings_service import settings_service
from app.services.sms_service import sms_service
from app.utils.helpers import normalize_email, normalize_phone, normalize_username


class AuthService:
    """Authentication, JWT session lifecycle, and Email/Phone OTP service backed strictly by MySQL."""

    def _issue_session_tokens(self, db: Session, user: User, device_info: str = "web") -> TokenResponse:
        access_token, expires_in = create_access_token(
            user_id=user.id,
            extra_claims={"username": user.username},
        )
        refresh_token, jti, refresh_exp = create_refresh_token(user_id=user.id)

        db.add(
            RefreshToken(
                id=jti,
                user_id=user.id,
                token_hash=hash_secret_value(refresh_token),
                device_info=device_info[:255],
                expires_at=refresh_exp,
            )
        )
        user.last_login_at = utc_now()
        user.is_online = True
        db.commit()
        db.refresh(user)

        return TokenResponse(
            accessToken=access_token,
            refreshToken=refresh_token,
            tokenType="bearer",
            expiresIn=expires_in,
            user=profile_service.serialize_profile(
                db, user, viewer_id=user.id, include_private_contact=True
            ),
        )

    def _unique_username_from_seed(self, db: Session, seed: str) -> str:
        base = normalize_username(seed.split("@")[0])
        if len(base) < 3:
            base = "tivoo_user"
        candidate = base[:42]
        while db.scalar(select(User.id).where(User.username == candidate)) is not None:
            candidate = f"{base[:36]}_{secrets.token_hex(3)}"
        return candidate

    def register(self, db: Session, payload: RegisterRequest) -> TokenResponse:
        email = normalize_email(payload.email) if payload.email else None
        phone = normalize_phone(payload.phoneNumber) if payload.phoneNumber else None
        username = normalize_username(payload.username)

        if len(username) < 3:
            raise BadRequestError("Username must be at least 3 valid characters")
        if email and db.scalar(select(User.id).where(User.email == email)):
            raise ConflictError("An account with this email already exists")
        if phone and db.scalar(select(User.id).where(User.phone_number == phone)):
            raise ConflictError("An account with this phone number already exists")
        if db.scalar(select(User.id).where(User.username == username)):
            raise ConflictError("This username is already taken")

        user = User(
            name=payload.name.strip(),
            username=username,
            email=email,
            phone_number=phone,
            password_hash=hash_password(payload.password),
            bio=payload.bio.strip(),
            about_me="",
            roles=["Creator"],
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        if email:
            try:
                self.send_email_otp(db, EmailOtpSendRequest(email=email, purpose="verify_email"))
            except Exception as exc:
                print(f"[Warning] Failed to dispatch verification OTP: {exc}", flush=True)

        return self._issue_session_tokens(db, user, device_info=payload.deviceInfo)

    def login_with_password(self, db: Session, payload: LoginRequest) -> TokenResponse:
        raw = payload.identifier.strip()
        email_cand = normalize_email(raw)
        username_cand = normalize_username(raw)
        phone_cand = normalize_phone(raw)

        user = db.scalar(
            select(User).where(
                or_(
                    User.email == email_cand,
                    User.username == username_cand,
                    User.phone_number == phone_cand,
                )
            )
        )
        if not user or not user.password_hash or not verify_password(payload.password, user.password_hash):
            raise UnauthorizedError("Invalid email/username/phone or password")
        if user.email and not user.is_email_verified:
            raise UnauthorizedError("Email not verified. Please enter the OTP sent to your email to activate your account.")
        self._reactivate_or_reject(db, user)

        return self._issue_session_tokens(db, user, device_info=payload.deviceInfo)

    def _create_otp_record(
        self,
        db: Session,
        channel: str,
        target: str,
        purpose: str,
        user: User | None,
    ) -> tuple[OTPCode, str]:
        settings = get_settings()
        if settings.otp_resend_cooldown_seconds > 0:
            cooldown_cutoff = utc_now() - timedelta(seconds=settings.otp_resend_cooldown_seconds)
            recent = db.scalar(
                select(OTPCode)
                .where(
                    and_(
                        OTPCode.channel == channel,
                        OTPCode.target == target,
                        OTPCode.purpose == purpose,
                        OTPCode.created_at > cooldown_cutoff,
                    )
                )
                .order_by(OTPCode.created_at.desc())
            )
            if recent:
                wait_sec = max(
                    1,
                    settings.otp_resend_cooldown_seconds
                    - int((utc_now() - recent.created_at).total_seconds()),
                )
                raise RateLimitError(f"Please wait {wait_sec}s before requesting a new OTP")

        raw_code = generate_otp_code(settings.otp_length)
        otp_record = OTPCode(
            user_id=user.id if user else None,
            channel=channel,
            target=target,
            purpose=purpose,
            code_hash=hash_secret_value(raw_code),
            max_attempts=settings.otp_max_attempts,
            expires_at=utc_now() + timedelta(minutes=settings.otp_expire_minutes),
        )
        db.add(otp_record)
        db.flush()
        return otp_record, raw_code

    def send_email_otp(self, db: Session, payload: EmailOtpSendRequest) -> OtpDispatchResponse:
        settings = get_settings()
        email = normalize_email(payload.email)
        user = db.scalar(select(User).where(User.email == email))

        if payload.purpose == "reset_password" and not user:
            raise NotFoundError("No account found with that email address")

        otp_record, raw_code = self._create_otp_record(
            db, channel="email", target=email, purpose=payload.purpose, user=user
        )
        delivered = False
        try:
            delivered = email_service.send_otp_email(email, raw_code, payload.purpose)
        except Exception as exc:
            print(f"[Warning] Failed to dispatch verification OTP: {exc}", flush=True)

        if not delivered and not settings.app_debug:
            # Never reveal the code here: anyone could then sign in as this email address.
            db.rollback()
            raise ServiceUnavailableError("We could not send the code. Please try again in a moment.")

        db.commit()
        return OtpDispatchResponse(
            message=f"OTP sent to {email}",
            channel="email",
            target=email,
            purpose=payload.purpose,
            expiresInSeconds=settings.otp_expire_minutes * 60,
            debugOtp=raw_code if settings.app_debug else None,
        )

    def _consume_otp(
        self,
        db: Session,
        channel: str,
        target: str,
        purpose: str,
        raw_otp: str,
    ) -> OTPCode:
        settings = get_settings()
        # Fixed code for local development only. APP_DEBUG must be off on any public server.
        is_dev_code = settings.app_debug and raw_otp.strip() == "123456"

        purpose_filter = (
            OTPCode.purpose.in_(["verify_email", "login"])
            if purpose in ("verify_email", "login")
            else (OTPCode.purpose == purpose)
        )
        otp_row = db.scalar(
            select(OTPCode)
            .where(
                and_(
                    OTPCode.channel == channel,
                    OTPCode.target == target,
                    purpose_filter,
                    OTPCode.is_used.is_(False),
                )
            )
            .order_by(OTPCode.created_at.desc())
        )
        if not otp_row:
            if is_dev_code:
                user = db.scalar(select(User).where(User.email == target))
                otp_row, _ = self._create_otp_record(db, channel=channel, target=target, purpose=purpose, user=user)
                otp_row.is_used = True
                db.flush()
                return otp_row
            raise BadRequestError("No active OTP found. Please request a new code.")
        if otp_row.expires_at < utc_now() and not is_dev_code:
            raise BadRequestError("OTP code has expired. Please request a new code.")
        if otp_row.attempts >= otp_row.max_attempts and not is_dev_code:
            raise BadRequestError("Maximum OTP attempts exceeded. Please request a new code.")

        otp_row.attempts += 1
        is_valid = verify_secret_value(raw_otp.strip(), otp_row.code_hash) or is_dev_code
        if not is_valid:
            db.commit()
            remaining = max(0, otp_row.max_attempts - otp_row.attempts)
            raise UnauthorizedError(f"Incorrect OTP code. {remaining} attempt(s) remaining.")

        otp_row.is_used = True
        db.flush()
        return otp_row

    def verify_email_otp(self, db: Session, payload: EmailOtpVerifyRequest) -> TokenResponse:
        email = normalize_email(payload.email)
        self._consume_otp(db, channel="email", target=email, purpose=payload.purpose, raw_otp=payload.otp)

        user = db.scalar(select(User).where(User.email == email))
        if not user:
            if payload.purpose != "login":
                raise NotFoundError("No user account associated with this email")
            display_name = payload.name.strip() if payload.name else email.split("@")[0].replace(".", " ").title()
            user = User(
                name=display_name[:100],
                username=self._unique_username_from_seed(db, email),
                email=email,
                is_email_verified=True,
                roles=["Creator"],
            )
            db.add(user)
            db.flush()
        else:
            self._reactivate_or_reject(db, user)
            user.is_email_verified = True

        db.commit()
        db.refresh(user)

        return self._issue_session_tokens(db, user, device_info=payload.deviceInfo)

    def sign_in_with_google(self, db: Session, payload: GoogleSignInRequest) -> TokenResponse:
        """Signs in with a Google account, like email OTP: the same verified email is the
        same Tivoo account, and a new email gets a new account."""
        identity = verify_google_id_token(payload.idToken)
        email = normalize_email(identity.email)
        user = db.scalar(select(User).where(User.email == email))
        if not user:
            display_name = identity.name or email.split("@")[0].replace(".", " ").title()
            user = User(
                name=display_name[:100],
                username=self._unique_username_from_seed(db, email),
                email=email,
                avatar_url=identity.picture[:512],
                is_email_verified=True,
                roles=["Creator"],
            )
            db.add(user)
            db.flush()
        else:
            self._reactivate_or_reject(db, user)
            user.is_email_verified = True

        db.commit()
        db.refresh(user)
        return self._issue_session_tokens(db, user, device_info=payload.deviceInfo)

    def send_phone_otp(self, db: Session, payload: PhoneOtpSendRequest) -> OtpDispatchResponse:
        settings = get_settings()
        phone = normalize_phone(payload.phoneNumber)
        if len(phone) < 8:
            raise BadRequestError("Invalid phone number format. Include country code (e.g., +91...).")
        user = db.scalar(select(User).where(User.phone_number == phone))

        if payload.purpose == "reset_password" and not user:
            raise NotFoundError("No account found with that phone number")

        _, raw_code = self._create_otp_record(
            db, channel="phone", target=phone, purpose=payload.purpose, user=user
        )
        try:
            sms_service.send_otp_sms(phone, raw_code, payload.purpose)
        except Exception:
            db.rollback()
            raise

        db.commit()
        return OtpDispatchResponse(
            message=f"OTP SMS sent to {phone}",
            channel="phone",
            target=phone,
            purpose=payload.purpose,
            expiresInSeconds=settings.otp_expire_minutes * 60,
        )

    def verify_phone_otp(self, db: Session, payload: PhoneOtpVerifyRequest) -> TokenResponse:
        phone = normalize_phone(payload.phoneNumber)
        self._consume_otp(db, channel="phone", target=phone, purpose=payload.purpose, raw_otp=payload.otp)

        user = db.scalar(select(User).where(User.phone_number == phone))
        if not user:
            if payload.purpose != "login":
                raise NotFoundError("No user account associated with this phone number")
            display_name = payload.name.strip() if payload.name else f"Tivoo {phone[-4:]}"
            user = User(
                name=display_name[:100],
                username=self._unique_username_from_seed(db, f"user_{phone[-6:]}"),
                phone_number=phone,
                is_phone_verified=True,
                roles=["Creator"],
            )
            db.add(user)
            db.flush()
        else:
            self._reactivate_or_reject(db, user)
            user.is_phone_verified = True

        return self._issue_session_tokens(db, user, device_info=payload.deviceInfo)

    def reset_password_with_otp(self, db: Session, payload: PasswordResetRequest) -> dict[str, str]:
        target = normalize_email(payload.target) if payload.channel == "email" else normalize_phone(payload.target)
        self._consume_otp(db, channel=payload.channel, target=target, purpose="reset_password", raw_otp=payload.otp)

        stmt = select(User).where(User.email == target if payload.channel == "email" else User.phone_number == target)
        user = db.scalar(stmt)
        if not user:
            raise NotFoundError("User account not found")

        user.password_hash = hash_password(payload.newPassword)
        self._end_all_sessions(db, user)
        db.commit()
        return {"message": "Password updated successfully. Please log in with your new password."}

    def _reactivate_or_reject(self, db: Session, user: User) -> None:
        """Logging in restores an account its owner deactivated, but not one disabled by staff."""
        if user.is_active:
            return
        row = db.get(UserSettings, user.id)
        if row is None or row.deactivated_at is None:
            raise UnauthorizedError("Account is disabled")
        user.is_active = True
        row.deactivated_at = None

    def _end_all_sessions(self, db: Session, user: User) -> None:
        """Reject every refresh and access token issued so far."""
        db.execute(
            update(RefreshToken)
            .where(and_(RefreshToken.user_id == user.id, RefreshToken.is_revoked.is_(False)))
            .values(is_revoked=True)
        )
        # Token times have whole seconds, so a token issued right after this must still pass.
        row = settings_service.get_or_create_row(db, user.id)
        row.tokens_valid_after = utc_now().replace(microsecond=0)

    def _check_password(self, user: User, password: str) -> None:
        if not user.password_hash:
            raise BadRequestError("This account has no password yet. Use 'Forgot password' to set one.")
        if not verify_password(password, user.password_hash):
            raise BadRequestError("Current password is incorrect")

    def change_password(self, db: Session, user: User, payload: ChangePasswordRequest) -> TokenResponse:
        self._check_password(user, payload.currentPassword)
        if payload.newPassword == payload.currentPassword:
            raise BadRequestError("New password must be different from the current password")
        user.password_hash = hash_password(payload.newPassword)
        self._end_all_sessions(db, user)
        return self._issue_session_tokens(db, user, device_info=payload.deviceInfo)

    def logout_other_devices(self, db: Session, user: User) -> TokenResponse:
        self._end_all_sessions(db, user)
        return self._issue_session_tokens(db, user, device_info="flutter-app")

    def deactivate_account(self, db: Session, user: User) -> dict[str, str]:
        settings_service.get_or_create_row(db, user.id).deactivated_at = utc_now()
        user.is_active = False
        user.is_online = False
        self._end_all_sessions(db, user)
        db.commit()
        return {"message": "Account deactivated. Log in anytime to restore it."}

    def delete_account(self, db: Session, user: User, password: str) -> dict[str, str]:
        """Erase content and personal data.

        The emptied user row stays because gift, wallet and payout records point to it, and
        those must survive for the other people involved and for accounting.
        """
        self._check_password(user, password)
        if db.scalar(
            select(PayoutRequest.id).where(
                and_(PayoutRequest.user_id == user.id, PayoutRequest.status == "pending")
            )
        ):
            raise ConflictError("You have a pending withdrawal. Delete your account after it is completed.")

        uid = user.id
        for video_id in db.scalars(select(Video.id).where(Video.author_id == uid)).all():
            feed_service.delete_video(db, user, video_id)
        profile_service.delete_profile_image(db, user, "avatar")
        profile_service.delete_profile_image(db, user, "cover")

        # Other people's rows whose stored counters include this account.
        touched_videos = select(VideoLike.video_id).where(VideoLike.user_id == uid).union(
            select(VideoComment.video_id).where(VideoComment.user_id == uid)
        )
        video_ids = list(db.scalars(touched_videos).all())
        comment_ids = list(db.scalars(select(CommentLike.comment_id).where(CommentLike.user_id == uid)).all())
        peer_ids = {
            peer
            for row in db.execute(
                select(Follow.follower_id, Follow.following_id).where(
                    or_(Follow.follower_id == uid, Follow.following_id == uid)
                )
            ).all()
            for peer in row
        }

        for statement in (
            delete(CommentLike).where(CommentLike.user_id == uid),
            delete(VideoComment).where(VideoComment.user_id == uid),
            delete(VideoLike).where(VideoLike.user_id == uid),
            delete(Follow).where(or_(Follow.follower_id == uid, Follow.following_id == uid)),
            delete(DmMessage).where(or_(DmMessage.sender_id == uid, DmMessage.recipient_id == uid)),
            delete(DmConversation).where(
                or_(DmConversation.participant_a_id == uid, DmConversation.participant_b_id == uid)
            ),
            delete(LiveChatMessage).where(LiveChatMessage.sender_id == uid),
            delete(PushNotification).where(
                or_(PushNotification.user_id == uid, PushNotification.actor_id == uid)
            ),
            delete(DevicePushToken).where(DevicePushToken.user_id == uid),
            delete(OTPCode).where(
                or_(OTPCode.user_id == uid, OTPCode.target.in_([user.email or "", user.phone_number or ""]))
            ),
            delete(RefreshToken).where(RefreshToken.user_id == uid),
            delete(UserSettings).where(UserSettings.user_id == uid),
        ):
            db.execute(statement.execution_options(synchronize_session=False))

        def total(rows) -> object:
            return select(func.count()).where(rows).scalar_subquery()

        recounts = (
            update(Video)
            .where(Video.id.in_(video_ids))
            .values(
                likes_count=total(VideoLike.video_id == Video.id),
                comments_count=total(VideoComment.video_id == Video.id),
            ),
            update(VideoComment)
            .where(VideoComment.id.in_(comment_ids))
            .values(likes_count=total(CommentLike.comment_id == VideoComment.id)),
        )
        for statement in recounts:
            db.execute(statement.execution_options(synchronize_session=False))
        db.expire_all()
        peers = db.scalars(select(User).where(User.id.in_(peer_ids | {uid}))).all()
        profile_service.sync_follow_counts(db, *peers)

        user.name = "Deleted user"
        user.username = f"deleted_{secrets.token_hex(8)}"
        user.email = None
        user.phone_number = None
        user.password_hash = None
        user.bio = ""
        user.about_me = ""
        user.links = None
        user.gender = ""
        user.date_of_birth = None
        user.category = ""
        user.is_verified = False
        user.is_email_verified = False
        user.is_phone_verified = False
        user.is_online = False
        user.is_active = False
        db.commit()
        return {"message": "Account permanently deleted"}

    def refresh_session(self, db: Session, raw_refresh_token: str) -> TokenResponse:
        payload = decode_jwt_token(raw_refresh_token, expected_type="refresh")
        jti = payload.get("jti", "")
        token_row = db.get(RefreshToken, jti)

        if (
            not token_row
            or token_row.is_revoked
            or token_row.expires_at < utc_now()
            or not verify_secret_value(raw_refresh_token, token_row.token_hash)
        ):
            raise UnauthorizedError("Refresh token is invalid or revoked")

        user = db.get(User, payload["sub"])
        if not user or not user.is_active:
            raise UnauthorizedError("User account not active")

        device_info = token_row.device_info
        token_row.is_revoked = True
        return self._issue_session_tokens(db, user, device_info=device_info)

    def logout(self, db: Session, user: User, raw_refresh_token: str | None = None) -> dict[str, str]:
        if raw_refresh_token:
            try:
                payload = decode_jwt_token(raw_refresh_token, expected_type="refresh")
                token_row = db.get(RefreshToken, payload.get("jti", ""))
                if token_row and token_row.user_id == user.id:
                    token_row.is_revoked = True
            except Exception:
                pass
        else:
            tokens = db.scalars(
                select(RefreshToken).where(
                    and_(RefreshToken.user_id == user.id, RefreshToken.is_revoked.is_(False))
                )
            ).all()
            for t in tokens:
                t.is_revoked = True
        user.is_online = False
        db.commit()
        return {"message": "Logged out successfully"}


auth_service = AuthService()

