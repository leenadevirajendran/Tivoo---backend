from __future__ import annotations
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class LiveChatCreateRequest(BaseModel):
    messageType: Literal["chat", "barrage", "heart"] = "chat"
    content: str = Field(..., min_length=1, max_length=500)
    colorHex: str = Field(default="#FFFFFF", pattern=r"^#[0-9A-Fa-f]{6}$")


class LiveChatMessageResponse(BaseModel):
    id: str
    roomId: str
    senderId: str
    senderName: str
    senderUsername: str
    senderAvatar: str = ""
    senderVerified: bool = False
    senderGifterLevel: int = 0
    messageType: str
    content: str
    colorHex: str
    isPinned: bool = False
    createdAt: datetime


class LiveChatListResponse(BaseModel):
    messages: list[LiveChatMessageResponse]
    total: int


class DmSendRequest(BaseModel):
    messageType: Literal["text", "image", "heart", "reel", "room_invite"] = "text"
    content: str = Field(default="", max_length=4000)
    mediaUrl: str | None = Field(default=None, max_length=512)
    # Required when messageType is "reel": the shared video. The server fills in the preview.
    videoId: str | None = Field(default=None, max_length=36)
    # Required when messageType is "room_invite": the chat room to join.
    roomId: str | None = Field(default=None, max_length=36)

    @model_validator(mode="after")
    def _check_payload(self) -> "DmSendRequest":
        if self.messageType == "reel":
            if not (self.videoId or "").strip():
                raise ValueError("videoId is required to share a reel")
        elif self.messageType == "room_invite":
            if not (self.roomId or "").strip():
                raise ValueError("roomId is required to invite someone to a chat room")
        elif self.messageType == "image":
            # A photo uploaded first through POST /api/dm/media; the caption is optional.
            if not (self.mediaUrl or "").strip():
                raise ValueError("mediaUrl is required to send a photo")
        elif not self.content.strip():
            raise ValueError("Message cannot be empty")
        return self


class DmMediaUploadResponse(BaseModel):
    """A photo stored for a chat; send it with messageType "image" and this mediaUrl."""

    mediaUrl: str
    width: int
    height: int


class DmReelPreview(BaseModel):
    """A shared reel inside a DM. Only present while the viewer is allowed to watch it."""

    videoId: str
    thumbnailUrl: str | None = None
    caption: str = ""
    authorId: str
    authorName: str
    authorUsername: str
    authorAvatar: str = ""


class DmRoomInvite(BaseModel):
    """A chat room invite inside a DM. isOpen turns false once the room has ended."""

    roomId: str
    topic: str
    hostId: str
    hostName: str
    hostAvatar: str = ""
    isOpen: bool


class DmMessageResponse(BaseModel):
    id: str
    conversationId: str
    senderId: str
    recipientId: str
    senderName: str
    senderUsername: str
    senderAvatar: str = ""
    messageType: str
    content: str
    mediaUrl: str | None = None
    reel: DmReelPreview | None = None
    roomInvite: DmRoomInvite | None = None
    isRead: bool
    readAt: datetime | None = None
    createdAt: datetime


class DmConversationResponse(BaseModel):
    id: str
    peerId: str
    peerName: str
    peerUsername: str
    peerAvatar: str = ""
    peerVerified: bool = False
    peerOnline: bool = False
    # When the peer last had the app open (null = hidden or more than 24 h ago). peerOnline = within 2 min.
    peerLastActiveAt: datetime | None = None
    lastMessage: str
    lastMessageTime: datetime
    unreadCount: int = 0


class DmInboxResponse(BaseModel):
    conversations: list[DmConversationResponse]
    total: int


class DmThreadListResponse(BaseModel):
    conversationId: str
    messages: list[DmMessageResponse]
    total: int
    page: int
    pageSize: int
    hasMore: bool
