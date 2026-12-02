from django.urls import path

from documents import views

urlpatterns = [
    path("files/upload", views.UploadFiles.as_view()),
    path("files/test", views.TestUpload.as_view()),
    path("files/my-uploads", views.MyUploads.as_view()),
    path("property-documents/upload", views.UploadPropertyDocuments.as_view()),
    path("property-documents/my-properties", views.MyProperties.as_view()),
    path("property-documents/Dashboard", views.Dashboard.as_view()),
    path("property-documents/download/<str:gid>/file/<str:file_type>", views.DownloadPropertyFile.as_view()),
]
