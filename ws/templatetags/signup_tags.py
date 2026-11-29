import enum
from collections import Counter
from collections.abc import Iterable, Iterator
from itertools import chain
from typing import Any

from django import template
from django.db.models import Q, QuerySet
from django.forms import HiddenInput
from mitoc_const import affiliations

import ws.utils.perms as perm_utils
from ws import models
from ws.enums import Program, TripType
from ws.forms import SignUpForm
from ws.mixins import LotteryPairingMixin
from ws.utils.dates import local_date
from ws.utils.membership import reasons_cannot_attend

register = template.Library()


@register.filter
def missed_lectures_for(participant, trip):
    if not participant:
        # They are either not logged in or have not yet created a participant
        # We handle both cases already
        return False
    return participant.missed_lectures_for(trip)


@register.filter
def should_renew_for(participant, trip):
    """NOTE: This uses the cache, should only be called if cache was updated."""
    return participant.should_renew_for(trip)


@register.filter
def dues_active(participant):
    """NOTE: This uses the cache, should only be called if cache was updated."""
    return participant.dues_active


def leader_signup_is_allowed(
    trip: models.Trip, participant: models.Participant
) -> bool:
    """Determine whether or not to display the leader signup form.

    Note: This is not validation - the user's ultimate ability to sign
    up by a leader is determined by the logic in the models and views.
    """
    if not (participant and participant.is_leader):
        return False
    trip_upcoming = local_date() <= trip.trip_date

    return (
        trip_upcoming
        and trip.allow_leader_signups
        and participant.can_lead(trip.program_enum)
    )


@register.inclusion_tag("for_templatetags/pairing_info.html")
def pairing_info(
    participant: models.Participant,
    user_viewing: bool = True,
    show_title: bool = False,
) -> dict[str, Any]:
    lotto = LotteryPairingMixin()
    lotto.participant = participant

    paired_par = lotto.paired_par
    pair_requests = lotto.pair_requests.order_by("name")

    # If paired with X, we don't want to say "X requested to be paired with you"
    if paired_par:
        pair_requests = pair_requests.exclude(pk=paired_par.pk)

    return {
        "participant": participant,
        "show_title": show_title,
        "user_viewing": user_viewing,
        "reciprocally_paired": lotto.reciprocally_paired,
        "paired_par": paired_par,
        "pair_requests": pair_requests,
    }


@register.inclusion_tag("for_templatetags/signup_for_trip.html", takes_context=True)
def signup_for_trip(context, trip, participant, existing_signup):
    """Display the appropriate signup controls for a given trip.

    Signups are forbidden in a number of cases (trip already happened, signups
    aren't open yet, et cetera). There are a number of special cases where
    signups might be allowed anyway (e.g. the participant is a MITOC leader).

    This tag displays the appropriate controls to the viewing participant.
    """
    context = {
        "user": context["user"],
        "trip": trip,
        "participant": participant,
        "existing_signup": existing_signup,
        "leader_signup_allowed": leader_signup_is_allowed(trip, participant),
    }

    if trip.signups_open or context["leader_signup_allowed"]:
        context["signup_form"] = SignUpForm(initial={"trip": trip})
        context["signup_form"].fields["trip"].widget = HiddenInput()

    return context


@register.inclusion_tag("for_templatetags/signup_modes/anonymous_signup.html")
def anonymous_signup(trip):
    """What to display in the signup section for anonymous users."""
    return {"trip": trip}


@register.inclusion_tag("for_templatetags/signup_modes/already_signed_up.html")
def already_signed_up(trip, signup):
    """What to display in the signup section when a SignUp object exists."""
    return {"trip": trip, "existing_signup": signup}


def _same_day_trips(participant, trip):
    """Return other trips this participant is on that take place on the same day."""
    if participant is None:
        return None

    signup_on_trip = Q(signup__participant=participant, signup__on_trip=True)

    return (
        models.Trip.objects.filter()
        .filter(trip_date=trip.trip_date)
        .filter(Q(leaders=participant) | signup_on_trip)
        # It shouldn't be possible for this template to be rendered if the viewer
        # is a leader or a participant on this trip. Cover it anyway.
        .exclude(pk=trip.pk)
        .distinct()
    )


@register.inclusion_tag("for_templatetags/signup_modes/signups_open.html")
def signups_open(user, participant, trip, signup_form, leader_signup_allowed):
    """What to display when signups are open for a trip."""
    return {
        "user": user,
        "trip": trip,
        "same_day_trips": _same_day_trips(participant, trip),
        "reasons_cannot_attend": list(reasons_cannot_attend(user, trip)),
        "signup_form": signup_form,
        "leader_signup_allowed": leader_signup_allowed,
    }


@register.inclusion_tag("for_templatetags/how_to_attend_trip.html")
def how_to_attend(trip, trip_inelegibility_reasons, user):
    """Display messages instructing the user how they can attend this trip."""
    return {
        "user": user,
        "show_membership_status": any(
            reason.related_to_membership for reason in trip_inelegibility_reasons
        ),
        "how_to_fix_messages": [
            reason.how_to_fix_for(trip) for reason in trip_inelegibility_reasons
        ],
    }


@register.inclusion_tag("for_templatetags/signup_modes/not_yet_open.html")
def not_yet_open(user, trip, signup_form, leader_signup_allowed):
    """What to display in the signup section when trip signups aren't open (yet)."""
    return {
        "trip": trip,
        "reasons_cannot_attend": list(reasons_cannot_attend(user, trip)),
        "signup_form": signup_form,
        "leader_signup_allowed": leader_signup_allowed,
    }


@register.inclusion_tag("for_templatetags/drop_off_trip.html")
def drop_off_trip(trip, existing_signup):
    return {"trip": trip, "existing_signup": existing_signup}


@register.inclusion_tag("for_templatetags/signup_table.html")
def signup_table(
    signups: QuerySet[models.SignUp],
    show_drivers: bool = False,
    all_participants: QuerySet[models.Participant] | None = None,
) -> dict[str, Any]:
    """Display a table of signups (either leaders or participants).

    The all_participants argument is especially useful for including leaders
    who do not have a signup object associated with them (e.g. the people who created
    the trip, or a chair who added themselves directly by editing the trip)
    """
    has_notes = any(s.notes for s in signups)

    # If there are participants not included in the signup list, put these
    # participants in the front of the list
    if all_participants:
        signed_up = {signup.participant.id for signup in signups}
        no_signup = all_participants.exclude(id__in=signed_up)
        fake_signups = [{"participant": leader} for leader in no_signup]
        # TODO: Combining fake dictionaries & real models isn't smart.
        signups = chain(fake_signups, signups)  # type: ignore[assignment]

    return {
        "signups": signups,
        "has_notes": has_notes,
        "show_drivers": show_drivers,
    }


@register.inclusion_tag("for_templatetags/trip_summary.html", takes_context=True)
def trip_summary(context, trip):
    return {
        "show_contacts": context["user"].is_authenticated,
        "show_email_box": perm_utils.is_chair(
            context["user"],
            trip.required_activity_enum(),
            allow_superusers=False,
        ),
        "show_program": trip.program_enum != Program.NONE,
        "show_trip_type": trip.trip_type_enum != TripType.NONE,
        "trip": trip,
    }


@register.inclusion_tag("for_templatetags/medical_table.html")
def medical_table(participants, hide_sensitive_info=False):
    return {"participants": participants, "hide_sensitive_info": hide_sensitive_info}


@register.inclusion_tag("for_templatetags/driver_table.html")
def driver_table(cars):
    return {"cars": cars}


@register.inclusion_tag("for_templatetags/not_on_trip.html")
def not_on_trip(trip, signups_on_trip, signups_off_trip):
    """Display a table of participants who're not on the given trip.

    Handles displaying all participants who were:
        1. Interested in a lottery trip
        2. Not given a slot on a FCFS trip or its waiting list
    """
    display_table = signups_on_trip or signups_off_trip

    # If all signups were placed on the trip, no sense displaying this table
    if trip.algorithm == "fcfs" and not signups_off_trip:
        display_table = False

    return {
        "trip": trip,
        "signups_on_trip": signups_on_trip,
        "signups_off_trip": signups_off_trip,
        "display_table": display_table,
    }


class SimpleMitAffiliation(enum.Enum):
    STUDENT = "MIT student"
    AFFILIATE = "MIT affiliate"
    OTHER = "other"


def _simple_mit_category(affiliation: affiliations.Affiliation) -> SimpleMitAffiliation:
    """Categorize affiliations into *simple* buckets for the treasurer.

    For reimbursement purposes, MIT only cares about these three categories.
    """
    # I really should have used an `Enum` type so `assert_never` would work here...
    if affiliation.CODE in (
        affiliations.MIT_UNDERGRAD.CODE,
        affiliations.MIT_GRAD_STUDENT.CODE,
    ):
        return SimpleMitAffiliation.STUDENT
    if affiliation.CODE == affiliations.MIT_AFFILIATE.CODE:
        return SimpleMitAffiliation.AFFILIATE
    return SimpleMitAffiliation.OTHER


def _counted_affiliations(affiliation_labels: Iterable[str]) -> Iterator[str]:
    for label, count in Counter(affiliation_labels).items():
        plural = "" if count == 1 else ("ni" if label.endswith("alum") else "s")
        yield f"{count} {label}{plural}"


@register.filter
def count_affiliations(participants: Iterable[models.Participant]) -> str:
    participant_affiliations = sorted(
        (par.affiliation_enum for par in participants),
        key=lambda aff: (
            list(SimpleMitAffiliation).index(_simple_mit_category(aff)),
            affiliations.ALL.index(
                affiliations.NON_AFFILIATE
                if aff == affiliations.DEPRECATED_STUDENT
                else aff
            ),
        ),
    )

    main_categories = ", ".join(
        _counted_affiliations(
            _simple_mit_category(aff).value for aff in participant_affiliations
        )
    )
    if not main_categories:
        return ""

    specific_affiliations = ", ".join(
        _counted_affiliations(
            ("Unspecified student" if aff.VALUE == "Student" else aff.VALUE)
            for aff in participant_affiliations
        )
    )
    return f"{main_categories} ({specific_affiliations})"


@register.filter
def count_signup_affiliations(signups: Iterable[models.SignUp]) -> str:
    return count_affiliations(signup.participant for signup in signups)
