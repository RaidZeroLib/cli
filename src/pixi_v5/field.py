"""A virtual competition switch on a V5 controller."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from pixi_v5.protocol import CompetitionFlags, CompetitionMode, Nack, NackCode, V5Error
from pixi_v5.v5 import Connection


class FieldControlError(V5Error):
    """The controller is available but cannot grant field control."""


class FieldControl:
    def __init__(self, connection: Connection):
        self.connection = connection
        self.active = False

    async def set_mode(self, mode: CompetitionMode) -> None:
        if not self.active:
            flags = (await self.connection.system_status()).competition
            if flags is None:
                raise FieldControlError("Cannot take control because field status is unknown")
            if CompetitionFlags.CONNECTED in flags:
                raise FieldControlError("The robot is already connected to field control")

        await self._request(mode)

    async def release(self) -> None:
        """Explicit release also clears an override left by a previous session."""
        await self._request(None)

    async def _request(self, mode: CompetitionMode | None) -> None:
        try:
            if mode is None:
                await self.connection.release_competition_control()
            else:
                await self.connection.set_competition_mode(mode)

            self.active = mode is not None
        except Nack as error:
            if error.code != NackCode.FIELD_CONTROL_REJECTED:
                raise
            # The controller clears the software override on field takeover.
            self.active = False
            raise FieldControlError("The controller rejected field control") from error


@asynccontextmanager
async def field_control(connection: Connection) -> AsyncGenerator[FieldControl, None]:
    """Release on orderly exit. Never enable driver control after a connection failure."""
    field = FieldControl(connection)
    yield field
    if field.active:
        await field.release()
