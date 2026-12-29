import base64
import csv
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app


TEST_ENDPOINT = "https://example-resource.cognitiveservices.azure.com"
OPERATION = TEST_ENDPOINT + "/contentunderstanding/analyzerResults/123?api-version=2025-11-01"


def json_bytes(value):
    return json.dumps(value).encode("utf-8")


@patch.dict("os.environ", {"CONTENT_UNDERSTANDING_ENDPOINT": TEST_ENDPOINT})
class AnalysisTests(unittest.TestCase):
    @patch("app.azure_token", return_value="token")
    @patch("app.azure_request")
    def test_extracts_lines_and_requests_deletion(self, request, token):
        request.side_effect = [
            (202, {"Operation-Location": OPERATION}, b""),
            (200, {}, json_bytes({"status": "Succeeded", "result": {"contents": [
                {"markdown": "# Dune\n\nFrank Herbert"}
            ]}})),
            (204, {}, b""),
        ]
        result = app.analyze_image(b"image")
        self.assertEqual(result, {"lines": ["Dune", "Frank Herbert"], "deleted": True})
        self.assertEqual(request.call_args_list[0].kwargs["data"], b"image")
        self.assertEqual(request.call_args_list[-1].kwargs["method"], "DELETE")
        self.assertEqual(request.call_args_list[-1].args[0], OPERATION)

    @patch("app.azure_token", return_value="token")
    @patch("app.azure_request")
    def test_deletion_failure_is_visible(self, request, token):
        request.side_effect = [
            (202, {"Operation-Location": OPERATION}, b""),
            (200, {}, json_bytes({"status": "Succeeded", "result": {"contents": []}})),
            HTTPError(OPERATION, 403, "forbidden", {}, None),
        ]
        self.assertEqual(app.analyze_image(b"image"), {"lines": [], "deleted": False})

    @patch("app.azure_token", return_value="token")
    @patch("app.azure_request")
    def test_invalid_result_still_requests_deletion(self, request, token):
        request.side_effect = [
            (202, {"Operation-Location": OPERATION}, b""),
            (200, {}, json_bytes({"status": "Succeeded", "result": {"contents": "invalid"}})),
            (204, {}, b""),
        ]
        with self.assertRaises(app.AnalysisError):
            app.analyze_image(b"image")
        self.assertEqual(request.call_args_list[-1].kwargs["method"], "DELETE")

    @patch("app.azure_token", return_value="token")
    @patch("app.azure_request")
    def test_rejects_untrusted_operation_location(self, request, token):
        request.return_value = (202, {"Operation-Location": "https://example.com/contentunderstanding/analyzerResults/123"}, b"")
        with self.assertRaises(app.AnalysisError):
            app.analyze_image(b"image")
        self.assertEqual(request.call_count, 1)

    def test_endpoint_rejects_non_azure_hosts_and_invalid_addresses(self):
        for endpoint in [
            "https://example.com",
            "https://example.com@example-resource.cognitiveservices.azure.com",
            "https://example-resource.cognitiveservices.azure.com.example.com",
            "http://example-resource.cognitiveservices.azure.com",
            "https://[invalid",
        ]:
            with self.subTest(endpoint=endpoint), patch.dict("os.environ", {"CONTENT_UNDERSTANDING_ENDPOINT": endpoint}):
                with self.assertRaises(app.AnalysisError):
                    app.endpoint_url()

    def test_endpoint_is_required(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaisesRegex(app.AnalysisError, "CONTENT_UNDERSTANDING_ENDPOINT"):
            app.endpoint_url()


@patch.dict("os.environ", {"CONTENT_UNDERSTANDING_ENDPOINT": TEST_ENDPOINT, "AZURE_OPENAI_DEPLOYMENT": "gpt-4.1"})
class SuggestionTests(unittest.TestCase):
    @patch("app.azure_request")
    def test_corrects_titles_and_preserves_ocr_evidence(self, request):
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "books": [{"titre": "Dune", "auteur": "Frank Herbert", "source_indices": [1]}]
        })}}]}
        request.return_value = (200, {}, json_bytes(response))
        lines = [{"id": 1, "text": "DUNE FRANK HERBRT"}]
        books = app.suggest_chunk(TEST_ENDPOINT, "token", lines)
        self.assertEqual(books, [{
            "titre": "DUNE", "auteur": "FRANK HERBERT",
            "source_indices": [1], "sources": ["DUNE FRANK HERBRT"], "warnings": [],
        }])
        payload = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(payload["response_format"]["type"], "json_schema")

    @patch("app.azure_request")
    def test_marks_fields_without_evidence_without_discarding_suggestions(self, request):
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "books": [{"titre": "Toast", "auteur": "Nigel Slater", "source_indices": [1]}]
        })}}]}
        request.return_value = (200, {}, json_bytes(response))
        book = app.suggest_chunk(TEST_ENDPOINT, "token", [{"id": 1, "text": "Nigel Slater"}])[0]
        self.assertEqual(book["titre"], "TOAST")
        self.assertEqual(book["warnings"], ["Titre inféré sans correspondance OCR évidente"])

    def test_evidence_matching_handles_ocr_errors_and_accents(self):
        self.assertTrue(app.source_has_anchor("L'ÉTRANGER", ["L ETRANGFR"]))
        self.assertTrue(app.source_has_anchor("FRANK HERBERT", ["DUNE FRANK HERBRT"]))
        self.assertFalse(app.source_has_anchor("TOAST", ["NIGEL SLATER"]))

    @patch("app.azure_request")
    def test_marks_identical_title_and_author(self, request):
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "books": [{"titre": "Frank Skinner", "auteur": "Frank Skinner", "source_indices": [1]}]
        })}}]}
        request.return_value = (200, {}, json_bytes(response))
        book = app.suggest_chunk(TEST_ENDPOINT, "token", [{"id": 1, "text": "FRANK SKINNER"}])[0]
        self.assertIn("Titre identique à l'auteur : à vérifier", book["warnings"])

    @patch("app.azure_request")
    def test_rejects_truncated_or_unsupported_evidence(self, request):
        for choice in [
            {"finish_reason": "length", "message": {"content": "{}"}},
            {"finish_reason": "stop", "message": {"content": json.dumps({
                "books": [{"titre": "Dune", "auteur": "", "source_indices": [42]}]
            })}},
        ]:
            request.return_value = (200, {}, json_bytes({"choices": [choice]}))
            with self.subTest(choice=choice), self.assertRaises(app.AnalysisError):
                app.suggest_chunk(TEST_ENDPOINT, "token", [{"id": 1, "text": "Dune"}])

    @patch("app.azure_token", return_value="token")
    @patch("app.suggest_chunk")
    def test_preserves_batches_and_only_deduplicates_shared_evidence(self, suggest, token):
        def fake_chunk(endpoint, credential, lines):
            ids = {line["id"] for line in lines}
            values = []
            if 48 in ids:
                values.append({"titre": "DUNE", "auteur": "FRANK HERBERT",
                               "source_indices": [48], "sources": ["Dune"]})
            if 51 in ids:
                values.append({"titre": "DUNE", "auteur": "FRANK HERBERT",
                               "source_indices": [51], "sources": ["Dune"]})
            return values

        suggest.side_effect = fake_chunk
        result = app.suggest_books([f"line {index}" for index in range(1, 52)])
        self.assertEqual([book["source_indices"] for book in result["books"]], [[48], [51]])
        self.assertEqual(suggest.call_count, 2)

    def test_invalid_input_is_rejected(self):
        for lines in ([], [" "], ["x" * (app.MAX_OCR_LINE_LENGTH + 1)], ["x"] * (app.MAX_OCR_LINES + 1)):
            with self.subTest(lines=len(lines)), self.assertRaises(app.AnalysisError):
                app.suggest_books(lines)

    @patch("app.azure_request")
    def test_uses_custom_model_deployment(self, request):
        request.return_value = (200, {}, json_bytes({"choices": [{
            "finish_reason": "stop", "message": {"content": '{"books":[]}'}
        }]}))
        with patch.dict("os.environ", {"AZURE_OPENAI_DEPLOYMENT": "mon-gpt"}):
            app.suggest_chunk(TEST_ENDPOINT, "token", [{"id": 1, "text": "Dune"}])
        self.assertIn("/deployments/mon-gpt/chat/completions", request.call_args.args[0])

    def test_rejects_invalid_model_deployment(self):
        for value in ("", "../autre", "gpt?api=1", "gpt/other"):
            with self.subTest(value=value), patch.dict("os.environ", {"AZURE_OPENAI_DEPLOYMENT": value}):
                with self.assertRaises(app.AnalysisError):
                    app.model_deployment()


@patch.dict("os.environ", {"AZURE_OPENAI_DEPLOYMENT": "gpt-4.1"})
class AuthorTests(unittest.TestCase):
    @patch("app.azure_request")
    def test_suggests_known_author_and_leaves_uncertain_title_empty(self, request):
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "authors": [{"id": 0, "auteur": "George Orwell"}, {"id": 1, "auteur": ""}]
        })}}]}
        request.return_value = (200, {}, json_bytes(response))
        books = [{"id": 0, "titre": "1984", "sources": []},
                 {"id": 1, "titre": "UNE LIGNE INCOMPRÉHENSIBLE", "sources": []}]
        authors = app.suggest_author_chunk(TEST_ENDPOINT, "token", books)
        self.assertEqual(authors, [{"id": 0, "auteur": "GEORGE ORWELL"}, {"id": 1, "auteur": ""}])
        payload = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(payload["response_format"]["json_schema"]["name"], "authors")

    @patch("app.azure_request")
    def test_rejects_missing_duplicate_or_unknown_ids(self, request):
        books = [{"id": 2, "titre": "1984", "sources": []}]
        for authors in ([], [{"id": 2, "auteur": "X"}, {"id": 2, "auteur": "Y"}],
                        [{"id": 3, "auteur": "X"}]):
            request.return_value = (200, {}, json_bytes({"choices": [{
                "finish_reason": "stop", "message": {"content": json.dumps({"authors": authors})}
            }]}))
            with self.subTest(authors=authors), self.assertRaises(app.AnalysisError):
                app.suggest_author_chunk(TEST_ENDPOINT, "token", books)

    def test_rejects_duplicate_ids_and_blank_titles(self):
        for books in (
            [{"id": 1, "titre": "", "sources": []}],
            [{"id": 1, "titre": "Dune", "sources": []}, {"id": 1, "titre": "Dune", "sources": []}],
        ):
            with self.subTest(books=books), self.assertRaises(app.AnalysisError):
                app.suggest_authors(books)


class ExportTests(unittest.TestCase):
    def test_saves_csv_in_downloads_without_overwriting_and_escapes_formulas(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "bibliotheque.csv").write_text("existing", encoding="utf-8")
            with patch("app.downloads_directory", return_value=path):
                result = app.export_csv([[" Dune ", "Frank Herbert"], ["=malicious", "+example"], ["", ""]])
            self.assertEqual(result["filename"], "bibliotheque (1).csv")
            self.assertEqual((path / "bibliotheque.csv").read_text(encoding="utf-8"), "existing")
            written = path / result["filename"]
            self.assertTrue(written.read_bytes().startswith(b"\xef\xbb\xbf"))
            with written.open(encoding="utf-8-sig", newline="") as file:
                self.assertEqual(list(csv.reader(file)), [
                    ["TITRE", "AUTEUR"], ["DUNE", "FRANK HERBERT"], ["'=MALICIOUS", "'+EXAMPLE"]
                ])

    def test_rejects_invalid_rows(self):
        with self.assertRaises(app.AnalysisError):
            app.export_csv([["Dune"]])


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = app.ThreadingHTTPServer((app.HOST, 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://{app.HOST}:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def post(self, value, origin=None):
        request = Request(
            self.base + "/api/analyze",
            data=json.dumps(value).encode(),
            headers={"Content-Type": "application/json", "Origin": origin or self.base},
        )
        return urlopen(request)

    @patch("app.analyze_image")
    def test_analysis_endpoint(self, analyze):
        analyze.return_value = {"lines": ["Dune"], "deleted": True}
        with self.post({"image": base64.b64encode(b"image").decode()}) as response:
            self.assertEqual(json.load(response), analyze.return_value)
        analyze.assert_called_once_with(b"image")

    @patch("app.suggest_books")
    def test_suggestion_endpoint(self, suggest):
        suggest.return_value = {"books": [{"titre": "DUNE", "auteur": "", "sources": ["Dune"]}]}
        request = Request(self.base + "/api/suggest", data=json.dumps({"lines": ["Dune"]}).encode(),
                          headers={"Content-Type": "application/json", "Origin": self.base})
        with urlopen(request) as response:
            self.assertEqual(json.load(response), suggest.return_value)
        suggest.assert_called_once_with(["Dune"])

    @patch("app.suggest_authors")
    def test_author_endpoint(self, suggest):
        suggest.return_value = {"authors": [{"id": 0, "auteur": "FRANK HERBERT"}]}
        book = {"id": 0, "titre": "DUNE", "sources": []}
        request = Request(self.base + "/api/authors", data=json.dumps({"books": [book]}).encode(),
                          headers={"Content-Type": "application/json", "Origin": self.base})
        with urlopen(request) as response:
            self.assertEqual(json.load(response), suggest.return_value)
        suggest.assert_called_once_with([book])

    @patch("app.export_csv")
    def test_export_endpoint(self, export):
        export.return_value = {"path": "C:\\Downloads\\bibliotheque.csv", "filename": "bibliotheque.csv"}
        request = Request(self.base + "/api/export", data=json.dumps({"rows": [["Dune", "Herbert"]]}).encode(),
                          headers={"Content-Type": "application/json", "Origin": self.base})
        with urlopen(request) as response:
            self.assertEqual(json.load(response), export.return_value)
        export.assert_called_once_with([["Dune", "Herbert"]])

    def test_rejects_cross_origin_and_bad_image(self):
        with self.assertRaises(HTTPError) as error:
            self.post({"image": "aW1hZ2U="}, "http://example.com")
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        with self.assertRaises(HTTPError) as error:
            self.post({"image": "invalid!"})
        self.assertEqual(error.exception.code, 400)
        error.exception.close()


if __name__ == "__main__":
    unittest.main()
