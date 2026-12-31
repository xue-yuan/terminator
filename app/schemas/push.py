from pydantic import AwareDatetime, BaseModel, Field


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushPrefs(BaseModel):
    """What a device is told about. Left out: kept as it is (on, for a new device)."""

    friend_workouts: bool | None = None
    high_fives: bool | None = None
    team_goal: bool | None = None
    rest_over: bool | None = None


class PushSubscriptionIn(PushPrefs):
    """A device's subscription, as the browser's PushSubscription.toJSON() has it."""

    endpoint: str = Field(max_length=2000)
    keys: PushKeys


class PushSubscriptionOut(BaseModel):
    endpoint: str
    friend_workouts: bool
    high_fives: bool
    team_goal: bool
    rest_over: bool


class PushKey(BaseModel):
    public_key: str | None  # the VAPID key to subscribe with; null: notifications are off
    rest_alerts: bool = False  # the server can tell a device its rest is over


class RestAlertIn(BaseModel):
    """A rest under way on this device: tell it when the rest is over."""

    endpoint: str = Field(max_length=2000)
    ends_at: AwareDatetime
    title: str = Field("Rest is over", max_length=100)
    body: str = Field("Time for your next set.", max_length=200)


class PushTest(BaseModel):
    endpoint: str = Field(max_length=2000)
