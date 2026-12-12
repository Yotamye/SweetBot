import os
import unittest
from io import BytesIO
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
from urllib.error import HTTPError

import boto3
from botocore.config import Config

from persistence import RequestError, S3Files, SupabaseFiles, Upload, configured_store
from server import MAX_PDF_BYTES, handler, storage_origin


class VercelHandlerTests(unittest.TestCase):
    @patch.dict(os.environ, {"VERCEL_URL": "sweetbot-test.vercel.app"}, clear=True)
    def test_function_serves_home_on_its_deployment_host(self):
        request = object.__new__(handler)
        request.headers = {"Host": "sweetbot-test.vercel.app"}
        request.path = "/"
        request.send_body = Mock()
        request.get_store = Mock()
        request.do_GET()
        self.assertEqual(request.send_body.call_args.args[0], 200)
        self.assertIn(b'id="register-form"', request.send_body.call_args.args[2])
        request.get_store.assert_not_called()
        self.assertIn("; Secure", request.session_cookie("test", 1))

    @patch.dict(os.environ, {
        "VERCEL_URL": "sweetbot-test.vercel.app",
        "VERCEL_PROJECT_PRODUCTION_URL": "sweetbot.vercel.app",
        "VERCEL_ENV": "preview",
    }, clear=True)
    def test_preview_keeps_the_production_alias_out_of_its_origins(self):
        request = object.__new__(handler)
        request.headers = {"Host": "sweetbot.vercel.app"}
        self.assertIsNone(request.request_origin())
        with patch.dict(os.environ, {"VERCEL_ENV": "production"}):
            self.assertEqual(request.request_origin(), "https://sweetbot.vercel.app")
        with patch.dict(os.environ, {"SWEETBOT_PUBLIC_URL": "https://sweetbot.example.com"}):
            request.headers["Host"] = "sweetbot.example.com"
            self.assertEqual(request.request_origin(), "https://sweetbot.example.com")


class ObjectStorageTests(unittest.TestCase):
    @patch("persistence.load_settings")
    @patch.dict(os.environ, {"DATABASE_URL": "postgresql://test@localhost/test"}, clear=True)
    def test_vendor_runtime_requires_private_object_storage(self, _settings):
        with self.assertRaisesRegex(ValueError, "SUPABASE_URL and SUPABASE_SECRET_KEY"):
            configured_store(require_object_storage=True)

    @patch("persistence.load_settings")
    @patch.dict(os.environ, {
        "DATABASE_URL": "postgresql://test@localhost/test",
        "SUPABASE_URL": "https://project.supabase.co",
        "SUPABASE_SECRET_KEY": "example",
    }, clear=True)
    def test_vercel_uses_the_private_supabase_bucket_from_the_connected_project(self, _settings):
        store = configured_store(require_object_storage=True)
        self.assertIsInstance(store.files, SupabaseFiles)
        self.assertEqual(store.files.bucket, "sweetbot-files")
        self.assertTrue(store.direct_uploads)
        self.assertEqual(storage_origin(), "https://project.supabase.co")

    @patch("persistence.uuid4")
    @patch("persistence.urlopen")
    def test_supabase_upload_signs_the_account_path_and_keeps_the_secret_on_the_server(self, open_request, make_uuid):
        upload_id = "a" * 32
        path = f"/object/upload/sign/sweetbot-files/staged-uploads/42/{upload_id}"
        make_uuid.return_value.hex = upload_id
        open_request.return_value = BytesIO(f'{{"url":"{path}?token=signed"}}'.encode())
        files = SupabaseFiles("https://project.supabase.co", "server-secret", "sweetbot-files")
        target = files.stage(42, "application/pdf", 6 * 1024**2)
        request = open_request.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://project.supabase.co/storage/v1" + path)
        self.assertEqual(request.get_header("Apikey"), "server-secret")
        self.assertEqual(target, {
            "id": upload_id, "url": request.full_url + "?token=signed", "headers": {"Content-Type": "application/pdf"},
        })

    @patch("persistence.urlopen")
    def test_supabase_reports_a_missing_owner_specific_object_as_not_found(self, open_request):
        open_request.side_effect = HTTPError(None, 400, "missing", {}, BytesIO(b'{"statusCode":"404"}'))
        files = SupabaseFiles("https://project.supabase.co", "server-secret", "sweetbot-files")
        with self.assertRaises(RequestError) as denied:
            files.consume(43, "a" * 32, "application/pdf", MAX_PDF_BYTES)
        self.assertEqual(denied.exception.status, 404)
        request = open_request.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/staged-uploads/43/" + "a" * 32))
        open_request.assert_called_once()

    def test_s3_adapter_writes_reads_and_deletes_an_object(self):
        client = Mock()
        body = BytesIO(b"%PDF-")
        client.get_object.return_value = {"Body": body}
        files = S3Files(client, "private-bucket")
        files.write("report-id", Upload("application/pdf", b"%PDF-"))
        self.assertEqual(files.read("report-id"), b"%PDF-")
        self.assertTrue(body.closed)
        files.delete("report-id")
        client.put_object.assert_called_once_with(
            Bucket="private-bucket", Key="report-id", Body=b"%PDF-", ContentType="application/pdf",
        )
        client.get_object.assert_called_once_with(Bucket="private-bucket", Key="report-id")
        client.delete_object.assert_called_once_with(Bucket="private-bucket", Key="report-id")

    def test_presigned_upload_binds_owner_type_and_length(self):
        client = boto3.client(
            "s3", endpoint_url="https://bucket-api.example.com", region_name="auto",
            aws_access_key_id="test", aws_secret_access_key="test",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        target = S3Files(client, "private-bucket").stage(42, "application/pdf", 6 * 1024**2)
        url = urlsplit(target["url"])
        self.assertRegex(target["id"], r"^[a-f0-9]{32}$")
        self.assertEqual(url.path, f"/private-bucket/staged-uploads/{target['id']}")
        self.assertEqual(target["headers"], {"Content-Type": "application/pdf", "x-amz-meta-sweetbot-owner": "42"})
        self.assertEqual(parse_qs(url.query)["X-Amz-SignedHeaders"], [
            "content-length;content-type;host;x-amz-meta-sweetbot-owner",
        ])

    def test_only_the_owner_can_read_and_remove_a_staged_file(self):
        data = b"%PDF-"
        client = Mock()
        body = MagicMock()
        body.__enter__.return_value = body
        client.get_object.return_value = {
            "Body": body, "Metadata": {"sweetbot-owner": "42"},
            "ContentType": "application/pdf", "ContentLength": len(data),
        }
        files = S3Files(client, "private-bucket")
        upload_id = "a" * 32
        with self.assertRaises(RequestError) as denied:
            files.consume(41, upload_id, "application/pdf", MAX_PDF_BYTES)
        self.assertEqual(denied.exception.status, 404)
        with self.assertRaises(RequestError) as invalid_type:
            files.consume(42, upload_id, "image/jpeg", MAX_PDF_BYTES)
        self.assertEqual(invalid_type.exception.status, 400)
        body.read.assert_not_called()
        client.delete_object.assert_not_called()
        client.get_object.return_value["Body"] = BytesIO(data)
        self.assertEqual(files.consume(42, upload_id, "application/pdf", MAX_PDF_BYTES), data)
        client.delete_object.assert_called_once_with(Bucket="private-bucket", Key=f"staged-uploads/{upload_id}")

    @patch("server.parse_report", return_value={"days": {}})
    def test_report_import_accepts_an_uploaded_file_reference(self, parse_report):
        request = object.__new__(handler)
        request.headers = Mock()
        request.headers.get.return_value = "80"
        request.headers.get_content_type.return_value = "application/json"
        request.read_json = Mock(return_value={"uploadId": "a" * 32, "filename": "test.pdf"})
        request.send_json = Mock()
        store = Mock()
        store.consume_upload.return_value = b"%PDF-"
        store.save_report.return_value = "12"
        store.reports.return_value = [{"id": "12"}]
        user = {"id": 42}
        request.import_report(store, user)
        store.consume_upload.assert_called_once_with(42, "a" * 32, "application/pdf", MAX_PDF_BYTES)
        parse_report.assert_called_once_with(b"%PDF-")
        store.save_report.assert_called_once_with(user, "test.pdf", b"%PDF-", {"days": {}})
        request.send_json.assert_called_once_with(200, {"id": "12"})
