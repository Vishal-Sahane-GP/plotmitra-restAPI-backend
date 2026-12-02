"""Plan checks: /api/v1/test/... (FastAPI's main.py) and the satellite tool's usage limit"""
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user
from accounts.services.users import get_user
from plans.services.limits import use_feature
from plans.services.tiers import require_feature


class SatelliteAccess(APIView):
    def post(self, request):
        use_feature(get_user(get_current_user(request)).id, "satellite")
        return Response({"access": True})


class TestFree(APIView):
    def get(self, request):
        return Response({"tier": "free", "user": get_current_user(request)})


class TestBasic(APIView):
    def get(self, request):
        require_feature(request, "plot_search")
        return Response({"tier": "basic", "message": "You have Basic access!"})


class TestPro(APIView):
    def get(self, request):
        require_feature(request, "owner_info")
        return Response({"tier": "pro", "message": "You have Pro access!"})
