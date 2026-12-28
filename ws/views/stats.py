import csv
import logging
from datetime import date, timedelta
from typing import Any, NamedTuple, TypedDict, cast
from urllib.parse import urlencode

from django.db.models import Q, QuerySet
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseRedirect,
)
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.csp import CSP
from django.utils.decorators import method_decorator
from django.utils.safestring import SafeString
from django.views.decorators.csp import csp_override
from django.views.generic import FormView, TemplateView

from ws import enums, forms, models
from ws.decorators import group_required
from ws.utils.dates import local_date
from ws.utils.member_stats import CacheStrategy

logger = logging.getLogger(__name__)


class StatsView(TemplateView):
    template_name = "stats/index.html"


class SearchFields(TypedDict):
    start_date: date
    end_date: date | None
    # String values can all be empty. If non-empty, they passed validation.
    q: str
    program: str
    winter_terrain_level: str
    trip_type: str


def summarize_filters(cleaned_data: SearchFields) -> str:
    """Provide a human summary of the query (for use in the leaderboard title)."""
    descriptors: list[str] = []
    comma_separated_extras: list[str] = []

    trip_type = (
        enums.TripType(cleaned_data["trip_type"]) if cleaned_data["trip_type"] else None
    )
    program = (
        enums.Program(cleaned_data["program"]) if cleaned_data["program"] else None
    )

    if trip_type:
        descriptors.append(trip_type.label)
    if cleaned_data["winter_terrain_level"]:
        descriptors.append(cleaned_data["winter_terrain_level"])

    if program:
        # Avoid mouthfuls like "Climbing gym climbing" or "Boating surfing"
        if trip_type:
            comma_separated_extras.append(program.label)
        else:
            descriptors.insert(0, program.label)

    if not descriptors:
        descriptors.append("All")
    if cleaned_data["q"]:
        descriptors.append(repr(cleaned_data["q"]))

    start_date = cleaned_data["start_date"]
    end_date = cleaned_data["end_date"]

    date_range = (
        f"between {start_date} and {end_date}" if end_date else f"since {start_date}"
    )

    summary = f"{' '.join(descriptors)} trips led {date_range}"
    return ", ".join([summary, *comma_separated_extras])


class LeaderboardRow(NamedTuple):
    leader: models.Participant
    total_trips_led: int
    trips_led_per_program: dict[enums.Program, list[models.Trip]]


class LeaderboardCell(NamedTuple):
    header: str
    contents: int | str | SafeString
    # If given, will be rendered in place of the full header (which will be a tooltip)
    icon: str | None
    plain_text_contents: str | None = None

    def is_trip_count(self) -> bool:
        return isinstance(self.contents, int)


class LeaderboardView(TemplateView, FormView):
    form_class = forms.TripSearchForm
    template_name = "stats/leaderboard.html"

    @method_decorator(group_required("leaders"))
    def dispatch(
        self, request: HttpRequest, *args: Any, **kwargs: Any
    ) -> HttpResponseBase:
        return super().dispatch(request, *args, **kwargs)

    def _default_start_date(self) -> date:
        return local_date() - timedelta(days=365)

    def form_valid(self, form: forms.TripSearchForm) -> HttpResponseRedirect:
        """Populate successful form contents into the URL."""
        params = {
            label: form.cleaned_data[label]
            for label in form.declared_fields
            if form.cleaned_data[label]
        }
        url = reverse(
            "leaderboard_csv" if self._is_csv_download(self.request) else "leaderboard"
        )
        if params:
            url += f"?{urlencode(params)}"
        return redirect(url)

    def _get_trips(self, cleaned_data: SearchFields) -> QuerySet[models.Trip]:
        specified_filters: dict[str, Any] = {
            "trip_date__gte": cleaned_data["start_date"]
        }
        specified_filters.update(
            {
                field: value
                for field, value in cleaned_data.items()
                if value and field in {"winter_terrain_level", "trip_type", "program"}
            }
        )
        if cleaned_data["end_date"]:
            specified_filters["trip_date__lte"] = cleaned_data["end_date"]

        return models.Trip.objects.filter(Q(**specified_filters))

    def get_rows(self, cleaned_data: SearchFields) -> list[LeaderboardRow]:
        """Produce the table rows describing the matched leaders."""
        total_trips_led: dict[models.Participant, int] = {}

        by_program: dict[
            models.Participant, dict[enums.Program, list[models.Trip]]
        ] = {}

        # We'll be counting trips in a variety of ways per-leader.
        # Rather than a bunch of SQL aggregations, just do it in plain Python.
        for trip in (
            self._get_trips(cleaned_data).order_by("id").prefetch_related("leaders")
        ):
            for leader in trip.leaders.all():
                total_trips_led[leader] = total_trips_led.get(leader, 0) + 1
                leader_count = by_program.setdefault(leader, {})
                leader_count.setdefault(trip.program_enum, []).append(trip)

        all_programs = sorted(
            {program for programs in by_program.values() for program in programs},
            key=lambda program: program.label,
        )

        return [
            LeaderboardRow(
                leader=participant,
                total_trips_led=total_trips_led[participant],
                trips_led_per_program={
                    program: by_program[participant].get(program, [])
                    # Note: it's important that all dicts be constructed in the same order.
                    for program in all_programs
                },
            )
            for participant in sorted(
                total_trips_led,
                # The leaderboard is primarily used for competition.
                # Sort by number of trips led, not just alphabetical.
                key=lambda par: (-total_trips_led[par], par.name, par.pk),
            )
        ]

    @staticmethod
    def _is_csv_download(request: HttpRequest) -> bool:
        return request.path.endswith(".csv")

    def _get_csv(self) -> HttpResponse:
        """Return a CSV after a succesful form validation."""
        form = self.form_class(self.request.GET.dict())
        assert form.is_valid()
        search_fields = self._get_search_fields(form)

        rows = self.get_rows(search_fields)

        filename = "leaderboard_" + (
            ",".join(f"{key}={value}" for key, value in search_fields.items() if value)
            + ".csv"
        )
        if not filename.isascii():
            # Yes, RFC 6266 exists to allow UTF-8 in filenames.
            # However, the values in the querystring are all validated as enum values.
            # And if I'm not using all-ASCII in those enums... what am I doing?
            logger.error(
                "Somehow generated a non-ASCII leaderboard CSV name %s", filename
            )
            filename = "leaderboard.csv"

        response = HttpResponse(
            content_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
        if rows:
            header = [
                "Name",
                "Email",
                "Trips led",
                *sorted(program.label for program in rows[0].trips_led_per_program),
            ]
            writer = csv.DictWriter(response, header)
            writer.writeheader()
            writer.writerows(
                {
                    "Name": row.leader.name,
                    "Email": row.leader.email,
                    "Trips led": row.total_trips_led,
                    **{
                        program.label: len(trips)
                        for (program, trips) in row.trips_led_per_program.items()
                    },
                }
                for row in rows
            )
        return response

    def get(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        # This view implements some form logic directly allowing query args.
        # So as to handle the case of loading the page with invalid args, validate!
        form = self.form_class(self.request.GET)
        if not form.is_valid():
            return self.form_invalid(form)

        if self._is_csv_download(request):
            return self._get_csv()

        return super().get(request, *args, **kwargs)

    def get_initial(self) -> dict[str, str]:
        """Use the querystring to populate the form."""
        initial = {
            label: self.request.GET.get(label, "")
            for label in self.form_class.declared_fields
        }
        if not initial["start_date"]:
            initial["start_date"] = self._default_start_date().isoformat()
        return initial

    def _get_search_fields(self, form: forms.TripSearchForm) -> SearchFields:
        assert form.is_valid()
        cleaned_data = cast(SearchFields, form.cleaned_data)
        # It's valid for there to be no start date in the querystring.
        # Still fall back though to the default!
        if not cleaned_data["start_date"]:
            return {**cleaned_data, "start_date": self._default_start_date()}
        return cleaned_data

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data()
        form = self.form_class(self.request.GET.dict())

        # We can only render a title & rows with a valid query.
        if not form.is_valid():
            return context
        search_fields = self._get_search_fields(form)
        rows = self.get_rows(search_fields)

        return {
            **context,
            "rows": rows,
            "leaderboard_title": summarize_filters(search_fields),
            # If the search restricts the view to just a few programs...
            "show_program_labels": (
                bool(rows) and len(rows[0].trips_led_per_program) < 6
            ),
        }


CHARTING_SCRIPTS = [
    "https://cdn.jsdelivr.net/npm/lodash@4.18.1/lodash.min.js",
    "https://cdn.jsdelivr.net/npm/vega@5.28.0",
    "https://cdn.jsdelivr.net/npm/vega-embed@6.25.0",
]


class MembershipStatsView(TemplateView):
    template_name = "stats/membership.html"

    def get_context_data(self, **kwargs):
        cache_strategy = self._validated_cache_strategy(self.request)

        context = super().get_context_data()
        context["cache_strategy"] = cache_strategy.value
        context["CHARTING_SCRIPTS"] = CHARTING_SCRIPTS

        if cache_strategy is CacheStrategy.FETCH_IF_STALE_ASYNC:
            # We can report the stats last retrieval *before* the XHR.
            # (This works because the API endpoint will *always* report the cache!)
            cached = models.MembershipStats.load()
            context["retrieved_at"] = cached.retrieved_at

        return context

    @staticmethod
    def _validated_cache_strategy(request: HttpRequest) -> CacheStrategy:
        cache_str = request.GET.get(
            "cache_strategy",
            CacheStrategy.FETCH_IF_STALE_ASYNC.value,  # "default"
        )
        return CacheStrategy(cache_str)

    @method_decorator(group_required("leaders"))  # TODO: Restrict to BOD only?
    @method_decorator(csp_override({"script-src": [CSP.SELF, *CHARTING_SCRIPTS]}))
    def dispatch(self, request, *args, **kwargs):
        try:
            self._validated_cache_strategy(request)
        except ValueError:
            # Just use the default, but redirect to make it clear it's not handled
            return redirect(reverse("membership_stats"))

        return super().dispatch(request, *args, **kwargs)
