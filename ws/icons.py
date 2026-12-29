from collections.abc import Mapping
from types import MappingProxyType

from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from ws import models
from ws.enums import Program, TripType

# If the trip is under this program, *always* use icon, regardless of trip type
PRIMARY_PROGRAMS = frozenset([Program.SERVICE, Program.SCHOOL_OF_ROCK])

ICON_BY_TRIP_TYPE: Mapping[TripType, str] = MappingProxyType(
    {
        TripType.HIKING: "fa-person-hiking",
        TripType.TRAIL_RUNNING: "fa-person-running",
        TripType.BC_SKIING: "fa-person-skiing",
        TripType.XC_SKIING: "fa-person-skiing-nordic",
        TripType.RESORT_SKIING: "fa-person-skiing",  # pro has `fa-ski-lift`
        TripType.ICE_SKATING: "fa-person-skating",  # pro has `fa-ice-skate`
        TripType.ICE_CLIMBING: "fa-icicles",
        TripType.SURFING: "fa-person-swimming",
        TripType.ULTIMATE: "fa-compact-disc",  # close enough (pro has `fa-flying-disc`)
        TripType.GYM_CLIMBING: "fa-hand-back-fist",
        TripType.SPORT_CLIMBING: "fa-hand-back-fist",
        TripType.TRAD_CLIMBING: "fa-hand-back-fist",
        TripType.BOULDERING: "fa-hands-holding",  # kinda looks like a spotter?
        TripType.MOUNTAIN_BIKING: "fa-person-biking",  # pro has `fa-person-biking-mountain`
        TripType.ROAD_BIKING: "fa-person-biking",
        TripType.YOGA: "fa-om",
    }
)

# Exhaustive mapping of every program to a distinct icon
ICON_BY_PROGRAM: Mapping[Program, str] = MappingProxyType(
    {
        Program.BIKING: "fa-person-biking",  # pro has `fa-person-biking-mountain`
        Program.BOATING: "fa-sailboat",
        Program.CABIN: "fa-house",
        Program.CIRCUS: "fa-users",
        Program.CLIMBING: "fa-hand-back-fist",
        Program.HIKING: "fa-person-hiking",
        Program.SCHOOL_OF_ROCK: "fa-school",
        Program.SERVICE: "fa-handshake-angle",
        Program.WINTER_NON_IAP: "fa-snowman",
        Program.WINTER_SCHOOL: "fa-snowflake",
        # No icon for the 'none' program
        Program.NONE: "",
    }
)


def fa_icon_for_trip(trip: models.Trip) -> str:
    """Return a FontAwesome icon that best describes this trip."""
    # Always give the same icon to certain programs
    if trip.program_enum in PRIMARY_PROGRAMS:
        return ICON_BY_PROGRAM[trip.program_enum]

    # Start with the trip types that have specific icons
    if trip.trip_type_enum in ICON_BY_TRIP_TYPE:
        return ICON_BY_TRIP_TYPE[trip.trip_type_enum]

    # After that, fall back to programs
    return ICON_BY_PROGRAM[trip.program_enum]


def _describe(trip: models.Trip) -> str:
    """Return a simple string describing the trip."""
    if trip.trip_type_enum in {TripType.NONE, TripType.OTHER}:
        return trip.get_program_display()
    return trip.get_trip_type_display()


def for_trip(trip: models.Trip) -> SafeString:
    """Return (safe) HTML with an icon that describes the trip."""
    icon = fa_icon_for_trip(trip)
    if not icon:
        return mark_safe("")  # (For consistent return type)
    title = escape(_describe(trip))

    # Almost everywhere else in the application, icons just add a visual aid.
    # But when we include an icon describing the type of trip, that's *information*,
    # and that information is not otherwise available. Use `aria-label`.
    html = f'<span data-uib-tooltip="{title}"><i class="fa-solid {icon}" aria-label="{title}"></i></span>'
    return mark_safe(html)  # ruff: ignore[suspicious-mark-safe-usage]
