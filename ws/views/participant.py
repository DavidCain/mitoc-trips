"""Views that interact with the Participant model.

The "Participant" is the core organization model of the trips system. Every
user who has completed the mandatory signup information is given a Participant
object that's linked to their user account.
"""

import logging
from typing import Any, Literal, TypedDict, cast

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseRedirect,
)
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import DeleteView, DetailView, FormView, TemplateView, View
from django.views.generic.detail import SingleObjectMixin
from kombu.exceptions import OperationalError

import ws.messages.leader
import ws.messages.lottery
import ws.messages.participant
import ws.utils.dates as date_utils
import ws.utils.feedback as feedback_utils
import ws.utils.perms as perm_utils
from ws import enums, forms, models, tasks, wimp
from ws.decorators import admin_only, group_required, user_info_required
from ws.middleware import RequestWithParticipant
from ws.mixins import LectureAttendanceMixin
from ws.templatetags.trip_tags import annotated_for_trip_list
from ws.utils.feedback import feedback_cutoff, without_old_feedback
from ws.utils.models import problems_with_profile

logger = logging.getLogger(__name__)


class _TripDescriptor(TypedDict):
    on_trip: QuerySet[models.Trip]
    creator: QuerySet[models.Trip]
    leader: QuerySet[models.Trip]
    wimp: QuerySet[models.Trip]

    waitlisted: QuerySet[models.Trip] | None


class GroupedTrips(TypedDict):
    current: _TripDescriptor
    past: _TripDescriptor


class DeleteParticipantView(DeleteView):
    model = models.Participant
    success_url = reverse_lazy("participant_lookup")

    def delete(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        redir = super().delete(request, *args, **kwargs)
        participant = self.object
        participant.user.delete()
        return redir

    @method_decorator(admin_only)
    def dispatch(
        self, request: HttpRequest, *args: Any, **kwargs: Any
    ) -> HttpResponseBase:
        return super().dispatch(request, *args, **kwargs)


class ParticipantEditMixin(TemplateView):
    """Updates a participant. Requires self.participant and self.user."""

    request: RequestWithParticipant

    template_name = "profile/edit.html"
    update_msg = "Personal information updated successfully"

    @property
    def user(self):
        raise NotImplementedError

    @property
    def participant(self) -> models.Participant:
        raise NotImplementedError

    @property
    def has_car(self) -> bool:
        return "has_car" in self.request.POST

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Return a dictionary primarily of forms for template rendering.

        Also includes a value for the "I have a car" checkbox.

        Outputs three types of forms:
            - Bound forms, if POSTed
            - Empty forms if GET, and no stored Participant data
            - Filled forms if GET, and Participant data exists

        Forms are bound to model instances for UPDATE if such instances exist.
        """
        post = self.request.POST if self.request.method == "POST" else None
        participant = self.participant

        # Access other models within participant
        car = participant and participant.car
        e_info = participant and participant.emergency_info
        e_contact = e_info and e_info.emergency_contact

        par_kwargs = {
            "prefix": "participant",
            "instance": participant,
            "user": self.user,
        }
        if not participant:
            par_kwargs["initial"] = {"email": self.user.email}
        elif (  # ruff: ignore[collapsible-if]
            participant.affiliation_dated or not participant.info_current
        ):
            # Nulling this out forces the user to consciously choose an accurate value
            # (Only null out the field if it's the user editing their own profile, though)
            if self.request.participant == participant:
                par_kwargs["initial"] = {"affiliation": None}

        verified_mit_emails = self.user.emailaddress_set.filter(
            verified=True, email__iendswith="mit.edu"
        ).exclude(
            # We let anybody self-report MIT alum status.
            # However, the alum subdomain should *not* be enough to claim MIT undergrad/grad.
            # At time of writing, one member had used this to unfairly pay MIT undergrad dues.
            email__iendswith="alum.mit.edu"
        )

        context = {
            # For everybody but an admin, `participant` is just `viewing_participant`
            "participant": participant,
            "medical_info_scrubbed": bool(
                participant and e_info and not e_info.allergies
            ),
            "has_mit_email": verified_mit_emails.exists(),
            "currently_has_car": bool(car),
            "participant_form": forms.ParticipantForm(post, **par_kwargs),
            "car_form": forms.CarForm(post, instance=car, prefix="car"),
            "emergency_info_form": forms.EmergencyInfoForm(
                post, instance=e_info, prefix="einfo"
            ),
            "emergency_contact_form": forms.EmergencyContactForm(
                post, instance=e_contact, prefix="econtact"
            ),
        }

        # Boolean: Already responded to question.
        # None: has not responded yet
        if post:
            context["has_car_checked"] = self.has_car
        elif participant:
            context["has_car_checked"] = bool(participant.car)
        else:
            context["has_car_checked"] = None

        return context

    def post(self, request, *args, **kwargs):
        """Validate POSTed forms, except CarForm if "no car" stated.

        Upon validation, redirect to homepage or `next` url, if specified.
        """
        context = self.get_context_data()
        required_dict = {
            "participant_form": context["participant_form"],
            "car_form": context["car_form"],
            "emergency_info_form": context["emergency_info_form"],
            "emergency_contact_form": context["emergency_contact_form"],
        }

        if not self.has_car:
            required_dict.pop("car_form")
            context["car_form"] = forms.CarForm()  # Avoid validation errors

        if all(form.is_valid() for form in required_dict.values()):
            orig_affiliation = self.participant and self.participant.affiliation
            participant = self._save_forms(self.user, required_dict)
            updating_self = participant == self.request.participant
            if updating_self:
                messages.success(request, self.update_msg)

            # We always store current affiliation when self-editing (even if
            # unchanged in the trips db) because affiliation could have changed
            # in the gear database via waivers, membership dues, etc.
            if updating_self or participant.affiliation != orig_affiliation:
                try:
                    tasks.update_participant_affiliation.delay(participant.pk)
                except OperationalError:
                    logger.exception(
                        "Unable to update affiliation to %s for participant %s",
                        participant.affiliation,
                        participant.pk,
                    )

            return self.success_redirect()

        return render(request, self.template_name, context)

    @transaction.atomic
    def _save_forms(self, user, post_forms):
        """Given completed, validated forms, handle saving all.

        If no CarForm is supplied, a participant's existing car will be removed.

        Returns the saved Participant object.

        :param post_forms: Dictionary of <template_name>: <form>
        """
        participant = post_forms["participant_form"].save(commit=False)
        if participant.pk:  # Existing participant! Lock for UPDATE now.
            # (we don't also lock other objects via JOIN since those can be NULL)
            models.Participant.objects.filter(pk=participant.pk).select_for_update()

        e_contact = post_forms["emergency_contact_form"].save()
        e_info = post_forms["emergency_info_form"].save(commit=False)
        e_info.emergency_contact = e_contact
        e_info = post_forms["emergency_info_form"].save()

        participant.user_id = user.id
        participant.emergency_info = e_info

        del_car = False
        try:
            car = post_forms["car_form"].save()
        except KeyError:  # No CarForm posted
            # If Participant existed and has a stored Car, mark it for deletion
            if participant.car:
                car = participant.car
                participant.car = None
                del_car = True
        else:
            participant.car = car

        if participant == self.request.participant:
            participant.profile_last_updated = date_utils.local_now()
        participant.save()
        if del_car:
            car.delete()
        return participant

    @method_decorator(login_required)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def success_redirect(self) -> HttpResponseRedirect:
        requested_next = self.request.GET.get("next", "/")

        return redirect(
            requested_next
            if url_has_allowed_host_and_scheme(
                requested_next,
                # Yes, this hardcodes the expected domain, somewhat breaking absolute URL locally.
                # But that's fine, we should *only* even be passing relative URLs anyway.
                allowed_hosts={"mitoc-trips.mit.edu"},
            )
            else "/"
        )


class EditParticipantView(ParticipantEditMixin, SingleObjectMixin):
    model = models.Participant

    @property
    def user(self):
        return self.participant.user

    @property
    def participant(self) -> models.Participant:
        if not hasattr(self, "object"):
            self.object = self.get_object()
        return cast(models.Participant, self.object)

    def success_redirect(self):
        return redirect(reverse("view_participant", args=(self.participant.id,)))

    @method_decorator(admin_only)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)


class EditProfileView(ParticipantEditMixin):
    @property
    def user(self):
        return self.request.user

    @property
    def participant(self):
        return self.request.participant

    def get(self, request, *args, **kwargs):
        for problem in problems_with_profile(request.participant):
            messages.info(request, problem.how_to_fix, extra_tags="safe")
        return super().get(request, *args, **kwargs)


class ParticipantLookupView(TemplateView, FormView):
    template_name = "participants/view.html"
    form_class = forms.ParticipantLookupForm

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data()
        context["user_viewing"] = False
        context["lookup_form"] = self.get_form(self.form_class)
        return context

    def form_valid(self, form):
        participant = form.cleaned_data["participant"]
        return redirect(reverse("view_participant", args=(participant.id,)))

    @method_decorator(group_required("leaders"))
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)


class ParticipantView(
    ParticipantLookupView,
    SingleObjectMixin,
    LectureAttendanceMixin,
):
    request: RequestWithParticipant
    model = models.Participant
    context_object_name = "participant"

    def get_queryset(self) -> QuerySet[models.Participant]:
        """Select related fields that will be displayed on the page."""
        par = super().get_queryset()
        return par.select_related(
            "emergency_info__emergency_contact",
            "car",
            "lotteryinfo",
        ).prefetch_related("lectureattendance_set")

    def get_trips(self) -> GroupedTrips:
        participant = self.object or self.get_object()

        today = date_utils.local_date()

        # reusable Query objects
        is_par = Q(signup__participant=participant)
        par_on_trip = is_par & Q(signup__on_trip=True)
        leading_trip = Q(leaders=participant)

        # Prefetch data to avoid n+1 queries enumerating trips
        prefetches = ["leaders__leaderrating_set"]

        # Trips where the user was participating
        trips = models.Trip.objects.filter(is_par).prefetch_related(*prefetches)
        accepted = trips.filter(par_on_trip)
        waitlisted = trips.filter(is_par, signup__waitlistsignup__isnull=False)

        trips_led = participant.trips_led.prefetch_related(*prefetches)

        # Avoid doubly-listing trips where they participated or led the trip
        created_but_not_on = (
            models.Trip.objects.filter(creator=participant)
            .prefetch_related(*prefetches)
            .exclude(leading_trip | par_on_trip)
        )

        def _get_current_trips(query: QuerySet[models.Trip]) -> QuerySet[models.Trip]:
            return query.filter(trip_date__gte=today).order_by(
                "trip_date",  # Upcoming trips first
                "-time_created",
            )

        def _get_past_trips(query: QuerySet[models.Trip]) -> QuerySet[models.Trip]:
            return query.filter(trip_date__lt=today).order_by(
                "-trip_date",  # Recent trips first
                "-time_created",
            )

        return {
            "current": {
                "on_trip": _get_current_trips(accepted),
                "waitlisted": _get_current_trips(waitlisted),
                "leader": _get_current_trips(trips_led),
                "creator": _get_current_trips(created_but_not_on),
                "wimp": _get_current_trips(participant.wimp_trips),
            },
            "past": {
                "on_trip": _get_past_trips(accepted),
                "waitlisted": None,
                "leader": _get_past_trips(trips_led),
                "creator": _get_past_trips(created_but_not_on),
                "wimp": _get_past_trips(participant.wimp_trips),
            },
        }

    @staticmethod
    def get_stats(trips: GroupedTrips) -> list[str]:
        if not any(trips["past"].values()):
            return []

        def count(
            key: Literal["on_trip", "creator", "leader", "wimp", "waitlisted"],
        ) -> str:
            matching_trips = trips["past"][key]
            assert matching_trips is not None  # waitlisted can be omitted
            num = len(matching_trips)
            plural = "" if num == 1 else "s"
            return f"{num} trip{plural}"

        # Stats that are always reported for leaders
        stats = [f"Attended {count('on_trip')}", f"Led {count('leader')}"]

        # Optional stats
        if trips["past"]["wimp"]:
            stats.append(f"WIMPed {count('wimp')}")
        if trips["past"]["creator"]:
            stats.append(f"Created (but wasn't on) {count('creator')}")

        return stats

    def _show_lecture_attendance(
        self,
        participant: models.Participant,
        *,
        attendance_years: set[int],
        user_viewing: bool,
        can_set_attendance: bool,
    ) -> bool:
        """Determine if we should render whether or not the participant attended lectures.

        This is surprisingly complicated.

        There are a few times of year where it's important to show "yes, you attended"
        1. The enrollment period where participants can record attendance (2nd lecture)
        2. The first week of WS, after lectures but before weekend trips
           (this is when participants may not have recorded attendance correctly)
           In later weeks, we'll enforce lecture attendance as part of trip signup.
        3. The participant was recorded *early* as having attended a year's lecture
           (applicable in 2024 and 2025, when special fall lectures were held)
        """
        if not date_utils.is_currently_iap():
            # Outside of WS, there's only one time it's relevant to show attendance.
            # That's in the fall, when we've supported recording *next* year's attendance.
            # (we did this in 2024 and 2025, and may or may not do it going forward)
            current_year = date_utils.local_now().year
            return any(year > current_year for year in attendance_years)

        show_attendance = can_set_attendance or date_utils.ws_lectures_complete()

        # We don't need to tell participants "You attended lectures!" later in WS.
        # This is because signup rules enforce lecture attendance *after* week 1.
        if (
            show_attendance
            and user_viewing
            and models.Trip.objects.filter(
                program=enums.Program.WINTER_SCHOOL.value,
                trip_date__gte=date_utils.jan_1(),
                trip_date__lt=date_utils.local_date(),
            )
        ):
            return False

        return show_attendance

    def _lecture_info(
        self,
        participant: models.Participant,
        user_viewing: bool,
    ) -> dict[str, bool]:
        """Describe the participant's lecture attendance, if applicable."""
        can_set_attendance = self.can_set_attendance(participant)

        attendance_years = {
            attendance.year for attendance in participant.lectureattendance_set.all()
        }
        show_attendance = self._show_lecture_attendance(
            participant,
            user_viewing=user_viewing,
            attendance_years=attendance_years,
            can_set_attendance=can_set_attendance,
        )

        return {
            "can_set_attendance": can_set_attendance,
            "show_attendance": show_attendance,
            "attended_lectures": participant.attended_lectures(date_utils.ws_year()),
        }

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        participant = self.object = self.get_object()
        trips = self.get_trips()

        e_info = participant.emergency_info
        e_contact = e_info.emergency_contact
        user_viewing = self.request.participant == participant

        return {
            **super().get_context_data(**kwargs),
            **self._lecture_info(participant, user_viewing),
            "car_form": participant.car and forms.CarForm(instance=participant.car),
            "emergency_contact_form": forms.EmergencyContactForm(instance=e_contact),
            "emergency_info_form": forms.EmergencyInfoForm(instance=e_info),
            "participant": participant,
            "ratings": participant.ratings(must_be_active=True),
            "stats": self.get_stats(trips),
            "trips": trips,
            "user_viewing": user_viewing,
            "wimp": self.wimp,
        }

    @property
    def wimp(self) -> models.Participant | None:
        """Return the current WIMP, if there is one & it's appropriate to display them."""
        participant = self.object

        # Regardless of time of year, or any upcoming WS trips, admins always see WIMP
        if self.request.user.is_superuser:
            return wimp.current_wimp()

        # If there aren't any upcoming trips (or trips today), don't show WIMP
        # This will ensure that we hide the WIMP when:
        # - It's not Winter School
        # - Winter School just ended, but `is_currently_iap()` can't tell
        # - The weekend just ended, and we don't yet have a new WIMP
        ws_trips = models.Trip.objects.filter(
            program=enums.Program.WINTER_SCHOOL.value,
            trip_date__gte=date_utils.local_date(),
        )
        if not ws_trips:
            return None

        # Participants don't need to know the WIMP, only leaders/chairs do
        if not (
            participant.can_lead(enums.Program.WINTER_SCHOOL)
            or perm_utils.is_chair(self.request.user, enums.Activity.WINTER_SCHOOL)
        ):
            return None

        return wimp.current_wimp()

    @method_decorator(user_info_required)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)


class ParticipantDetailView(ParticipantView, FormView, DetailView):
    request: RequestWithParticipant

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        participant = self.object

        show_feedback = self.request.GET.get("show_feedback", "0") not in {"0", ""}
        if show_feedback:
            logger.info(
                "%s (#%d) viewed feedback for %s (#%d)",
                self.request.participant,
                self.request.participant.pk,
                participant,
                participant.pk,
            )

        feedback = feedback_utils.for_feedback_table_display(
            participant.feedback_set,
            viewing_participant=self.request.participant,
        )

        has_old_feedback = feedback.filter(time_created__lt=feedback_cutoff()).exists()
        assert self.request.user.is_authenticated  # Ensured by dispatch
        show_old_feedback = perm_utils.chair_activities(
            self.request.user, allow_superusers=True
        )

        return {
            **context,
            "display_log_notice": show_feedback,
            "hide_comments": not show_feedback,
            "all_feedback": (
                feedback if show_old_feedback else without_old_feedback(feedback)
            ),
            "has_old_feedback": has_old_feedback,
        }

    def dispatch(self, request, *args, **kwargs):
        if request.participant == self.get_object():
            return redirect(reverse("home"))
        return super().dispatch(request, *args, **kwargs)


class ProfileView(ParticipantView):
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        args = self.request.GET
        context["just_signed"] = args.get("event") == "signing_complete"
        return context

    @staticmethod
    def render_landing_page(request: HttpRequest) -> HttpResponse:
        today = date_utils.local_date()
        current_trips = annotated_for_trip_list(
            models.Trip.objects.filter(trip_date__gte=today).order_by(
                "trip_date", "-time_created"
            )
        )

        context = {
            "current_trips": current_trips,
            "previous_lookup_date": today - models.Trip.TRIPS_LOOKBACK,
        }

        num_trips = len(current_trips)  # Use len to avoid extra query

        # If we don't have many upcoming trips, show some recent ones
        if num_trips < 8:
            extra_trips = max(2, 8 - num_trips)
            context["recent_trips"] = annotated_for_trip_list(
                models.Trip.objects.filter(trip_date__lt=today).order_by(
                    "-trip_date", "-time_created"
                )[:extra_trips]
            )

        return render(request, "home.html", context)

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.render_landing_page(request)
        if not request.participant:
            return redirect(reverse("edit_profile"))

        # We _really_ want accurate information on affiliation.
        # Immediately redirect people so we can get updated affiliation
        if request.participant.affiliation_dated:
            return redirect(reverse("edit_profile"))

        ws.messages.leader.Messages(request).supply()
        ws.messages.participant.Messages(request).supply()
        ws.messages.lottery.Messages(request).supply()

        return super().get(request, *args, **kwargs)

    def get_object(self, queryset=None):
        self.kwargs["pk"] = self.request.participant.id
        return super().get_object(queryset)

    # Login is not required - we'll handle that in `get()`
    def dispatch(self, request, *args, **kwargs):
        return View.dispatch(self, request, *args, **kwargs)
