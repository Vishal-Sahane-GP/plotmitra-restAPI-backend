from django.http import JsonResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from common.exceptions import BAD_REQUEST, SERVER_ERROR


class Root(APIView):
    def get(self, request):
        return Response({"message": "Map Analytics API", "status": "running"})


class Health(APIView):
    def get(self, request):
        return Response({"status": "healthy"})


def not_found(request, exception=None):
    return JsonResponse({"detail": "Not Found"}, status=404)


def bad_request(request, exception=None):
    return JsonResponse({"detail": BAD_REQUEST}, status=400)


def server_error(request):
    """Only for errors outside the views; those inside are answered by common.exceptions.exception_handler"""
    return JsonResponse({"detail": SERVER_ERROR}, status=500)
