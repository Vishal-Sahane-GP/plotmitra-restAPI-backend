from django.urls import path

from analytics.views import dashboard, stats

# Under /api/analytics/
urlpatterns = [
    path("track/visit", stats.TrackVisit.as_view()),
    path("track/event", stats.TrackEvent.as_view()),
    path("track/heartbeat", stats.TrackHeartbeat.as_view()),
    path("stats/overview", stats.StatsOverview.as_view()),
    path("stats/live", stats.StatsLive.as_view()),
    path("stats/daily-active-users", stats.DailyActiveUsers.as_view()),
    path("stats/daily-active-users-range", stats.DailyActiveUsersRange.as_view()),
    path("dashboard/user-stats", dashboard.UserStats.as_view()),
    path("user/<str:mobile>", dashboard.UserActivity.as_view()),
    path("summary", dashboard.Summary.as_view()),
    path("registrations", dashboard.Registrations.as_view()),
    path("events", dashboard.Events.as_view()),
    path("sessions", dashboard.Sessions.as_view()),
    path("usage", dashboard.Usage.as_view()),
    path("subscriptions", dashboard.Subscriptions.as_view()),
    path("retention", dashboard.Retention.as_view()),
    path("locations", dashboard.Locations.as_view()),
    path("locations/points", dashboard.LocationPoints.as_view()),
    path("locations/<str:user_id>", dashboard.UserLocations.as_view()),
]
