from django.db import models
from django.utils import timezone


class UploadedFile(models.Model):
    """Existing `uploaded_files` table"""

    filename = models.CharField(max_length=255)
    original_filename = models.CharField(max_length=255)
    file_type = models.CharField(max_length=50)  # "pdf" or "cad"
    mime_type = models.CharField(max_length=100)
    file_size = models.IntegerField()
    file_path = models.CharField(max_length=500, null=True)
    # Always empty in the live data: rows are found by uploaded_by. Keep it empty, because the column
    # refers to users.id and a filled value would stop "delete account" from removing the user.
    user_id = models.IntegerField(null=True)
    uploaded_by = models.CharField(max_length=20, null=True)  # 10 digits; some old rows have 91 in front
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        managed = False
        db_table = "uploaded_files"


class PropertyDocument(models.Model):
    """Existing `property_documents` table. The file columns hold the path on the server's disk."""

    gid = models.CharField(max_length=20, unique=True)  # P251202-001
    district = models.CharField(max_length=100)
    taluka = models.CharField(max_length=100)
    village = models.CharField(max_length=100)
    email = models.CharField(max_length=100)
    file_7_12 = models.CharField(max_length=500, null=True)
    file_mojni = models.CharField(max_length=500, null=True)
    file_architecture = models.CharField(max_length=500, null=True)
    remark = models.TextField(null=True)
    uploaded_by = models.CharField(max_length=20)  # users.mobile, with 91
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "property_documents"
