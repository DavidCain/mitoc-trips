import io
import json
import logging
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from types import MappingProxyType

from mitoc_const import affiliations

from ws import enums, models, settings
from ws.lottery.handle import (
    SingleTripParticipantHandler,
    WinterSchoolParticipantHandler,
)
from ws.lottery.rank import SingleTripParticipantRanker, WinterSchoolParticipantRanker
from ws.utils.dates import closest_wed_at_noon, local_now

# Map two-letter codes to a human-readable label
AFFILIATION_MAPPING: Mapping[str, str] = MappingProxyType(
    {
        # Excludes the deprecated student code (it's been many years!)
        aff.CODE: aff.VALUE
        for aff in affiliations.ALL
    }
)
logger = logging.getLogger(__name__)


class LotteryRunner:
    """Parent class for a lottery executor.

    Instances of this class may be executed to perform the lottery mechanism
    for one or more trips.
    """

    def __init__(self) -> None:
        # Get a logger instance that captures activity for _just_ this run
        self.logger = logging.getLogger(self.logger_id)
        self.logger.setLevel(logging.DEBUG)

        self._participants_seen: dict[int, bool] = {}
        self._participants_handled: dict[int, bool] = {}

    @property
    def logger_id(self) -> str:
        """Get a unique logger object per each instance."""
        return f"{__name__}.{id(self)}"

    def handled(self, participant: models.Participant) -> bool:
        return self._participants_handled.get(participant.pk, False)

    def seen(self, participant: models.Participant) -> bool:
        return self._participants_seen.get(participant.pk, False)

    def mark_handled(
        self,
        participant: models.Participant,
        handled: bool = True,
    ) -> None:
        self._participants_handled[participant.pk] = handled

    def mark_seen(
        self,
        participant: models.Participant,
        seen: bool = True,
    ) -> None:
        self._participants_seen[participant.pk] = seen

    def signup_to_bump(self, trip: models.Trip) -> models.SignUp | None:
        """Which participant to bump off the trip if another needs a place.

        By default, just goes with the last-ordered participant.
        Standard use case: Somebody needs to be bumped so a driver may join.
        """
        return trip.signup_set.filter(on_trip=True).last()

    def __call__(self):
        raise NotImplementedError("Subclasses must implement lottery behavior")


class SingleTripLotteryRunner(LotteryRunner):
    """Place participants vying for spots on a single trip."""

    def __init__(self, trip: models.Trip) -> None:
        self.trip = trip
        super().__init__()
        self.configure_logger()

    @property
    def logger_id(self) -> str:
        """Get a constant logger identifier for each trip."""
        return f"{__name__}.trip.{self.trip.pk}"

    def configure_logger(self) -> None:
        """Configure a stream to save the log to the trip."""
        self.log_stream = io.StringIO()

        self.handler = logging.StreamHandler(stream=self.log_stream)
        self.handler.setLevel(logging.DEBUG)
        self.logger.addHandler(self.handler)

    def _make_fcfs(self) -> None:
        """After lottery execution, mark the trip FCFS & write out the log."""
        self.trip.algorithm = "fcfs"
        self.trip.lottery_log = self.log_stream.getvalue()
        self.log_stream.close()
        self.trip.save()

    def __call__(self) -> None:
        if self.trip.algorithm != "lottery":
            self.log_stream.close()
            return

        # Regular (during IAP) winter trips *always* run with the multi-trip runner.
        # Refuse to do anything in that event!
        # (We should never have allowed calling this, so log an error to track down)
        if self.trip.program_enum == enums.Program.WINTER_SCHOOL:
            logger.error("Cannot run WS trip #{self.trip.pk} as a single trip lottery!")
            self.log_stream.close()
            return

        self.logger.info("Randomly ordering (preference to MIT affiliates)...")
        ranked_participants = list(SingleTripParticipantRanker(self.trip))

        if not ranked_participants:
            self.logger.info("No participants signed up.")
            self.logger.info("Converting trip to first-come, first-serve.")
            self._make_fcfs()
            return

        self.logger.info("Participants will be handled in the following order:")
        max_len = max(len(par.name) for par, _ in ranked_participants)
        for i, (par, key) in enumerate(ranked_participants, start=1):
            affiliation = par.get_affiliation_display()
            self.logger.info(
                f"{i:3}. {par.name:{max_len + 3}} ({affiliation}, {key})"  # ruff: ignore[logging-f-string]
            )

        self.logger.info(50 * "-")
        for participant, _ in ranked_participants:
            par_handler = SingleTripParticipantHandler(participant, self, self.trip)
            par_handler.place_participant()
        self._make_fcfs()


class WinterSchoolLotteryRunner(LotteryRunner):
    def __init__(self, execution_datetime: datetime | None = None) -> None:
        self.execution_datetime = execution_datetime or local_now()
        self.ranker = WinterSchoolParticipantRanker(self.execution_datetime)
        super().__init__()
        self.configure_logger()

    def configure_logger(self) -> None:
        """Configure a stream to save the log to the trip."""
        datestring = datetime.strftime(local_now(), "%Y-%m-%dT:%H:%M:%S")
        filename = Path(settings.WS_LOTTERY_LOG_DIR, f"ws_{datestring}.log")
        self.handler = logging.FileHandler(filename)
        self.handler.setLevel(logging.DEBUG)
        self.logger.addHandler(self.handler)

    def __call__(self) -> None:
        self.logger.info(
            "Running the Winter School lottery for %s", self.execution_datetime
        )
        self.assign_trips()
        self.free_for_all()
        self.handler.close()

    def free_for_all(self) -> None:
        """Make trips first-come, first-serve.

        Trips re-open Wednesday at noon, close at midnight on Thursday.
        """
        self.logger.info("Making all lottery trips first-come, first-serve")
        ws_trips = models.Trip.objects.filter(program=enums.Program.WINTER_SCHOOL.value)
        noon = closest_wed_at_noon()
        for trip in ws_trips.filter(algorithm="lottery"):
            trip.make_fcfs(signups_open_at=noon)
            trip.save()

    def signup_to_bump(self, trip: models.Trip) -> models.SignUp | None:
        return self.ranker.lowest_non_driver(trip)

    def assign_trips(self) -> None:
        num_participants = self.ranker.participants_to_handle().count()
        self.logger.info(
            "%s participants signed up for trips this week", num_participants
        )
        for global_rank, (participant, key) in enumerate(self.ranker, start=1):
            # get_affiliation_display() includes extra explanatory text we don't need
            affiliation = AFFILIATION_MAPPING[participant.affiliation]
            handling_header = [f"\nHandling {participant}", f"({affiliation}, {key})"]
            self.logger.debug("\n".join(handling_header))
            self.logger.debug("-" * max(len(line) for line in handling_header))
            par_handler = WinterSchoolParticipantHandler(participant, self)

            json_result = par_handler.place_participant()
            if json_result is not None:
                json_result.update(
                    {"global_rank": global_rank, "has_flaked": key.flake_factor > 0}
                )
                self.logger.debug("RESULT: %s", json.dumps(json_result))
