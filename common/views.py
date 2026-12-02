from django.http import HttpResponse, JsonResponse
from rest_framework.response import Response
from rest_framework.views import APIView


class Root(APIView):
    def get(self, request):
        return Response({"message": "Map Analytics API", "status": "running"})


class Health(APIView):
    def get(self, request):
        return Response({"status": "healthy"})


def not_found(request, exception=None):
    return JsonResponse({"detail": "Not Found"}, status=404)


def server_error(request):
    return HttpResponse("Internal Server Error", status=500, content_type="text/plain; charset=utf-8")
