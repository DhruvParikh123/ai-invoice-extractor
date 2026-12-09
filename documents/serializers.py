import os
from rest_framework import serializers
# pyrefly: ignore [missing-import]
from .models import InvoiceDocument
from invoices.models import Invoice


class InvoiceDocumentSerializer(serializers.ModelSerializer):
    """
    Serializer for InvoiceDocument model.
    Handles upload, metadata extraction, and retrieval.
    """
    invoice_number = serializers.CharField(source="invoice.invoice_number", read_only=True)
    uploaded_by_username = serializers.CharField(source="uploaded_by.username", read_only=True)
    document_type_display = serializers.CharField(source="get_document_type_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    file_url = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    preview_url = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceDocument
        fields = [
            "id",
            "invoice",
            "invoice_number",
            "uploaded_by",
            "uploaded_by_username",
            "document_type",
            "document_type_display",
            "description",
            "file",
            "file_url",
            "download_url",
            "preview_url",
            "file_name",
            "file_type",
            "file_size",
            "status",
            "status_display",
            "ocr_extracted_text",
            "ai_raw_data",
            "uploaded_at",
            "processed_at",
        ]
        read_only_fields = [
            "id",
            "file_url",
            "download_url",
            "preview_url",
            "file_size",
            "uploaded_at",
            "processed_at",
            "uploaded_by",
        ]
        extra_kwargs = {
            "file_name": {"required": False},
            "file_type": {"required": False},
            "document_type": {"required": False},
            "description": {"required": False},
        }

    def get_file_url(self, obj):
        if bool(getattr(obj, "file", None)):
            try:
                rel_url = obj.file_url or obj.file.url
                request = self.context.get("request")
                if request and rel_url:
                    return request.build_absolute_uri(rel_url)
                return rel_url
            except ValueError:
                return None
        return None

    def get_download_url(self, obj):
        return self.get_file_url(obj)

    def get_preview_url(self, obj):
        return self.get_file_url(obj)

    def validate_file(self, value):
        from .file_security import validate_uploaded_file
        validate_uploaded_file(value)
        return value

    def create(self, validated_data):
        from .file_security import sanitize_filename
        file_obj = validated_data.get("file")
        if file_obj:
            clean_name = sanitize_filename(validated_data.get("file_name") or file_obj.name)
            validated_data["file_name"] = clean_name
            
            ext = os.path.splitext(clean_name)[1].lstrip(".").upper()
            if not validated_data.get("file_type"):
                validated_data["file_type"] = ext if ext else "UNKNOWN"
            
            validated_data["file_size"] = getattr(file_obj, "size", 0)

        request = self.context.get("request")
        if request and hasattr(request, "user") and request.user.is_authenticated:
            validated_data["uploaded_by"] = request.user

        return super().create(validated_data)
