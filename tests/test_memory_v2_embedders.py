"""amber3000's Memory v2 embedders (Stage 4): presets, the owner's choice,
API keys, and the two adapters. No network, no model: the API client and
the model are fakes; the secrets file is a temporary one.
"""

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from core.memory_v2.embedders import PRESETS, build_embedder, read_choice, write_choice
from core.memory_v2.embedders.api import ApiEmbedder
from core.memory_v2.embedders.config import EmbedderChoice, load_api_key
from core.memory_v2.embedders.local import LocalEmbedder
from core.memory_v2.paths import resolve_paths
from memory_system.retrieval import vectors


class FakeClient:
    """Records embeddings.create calls; replies out of order on purpose."""

    def __init__(self, dims):
        self.calls, self.dims = [], dims
        self.embeddings = SimpleNamespace(create=self.create)

    def create(self, **options):
        self.calls.append(options)
        data = [SimpleNamespace(index=i, embedding=[float(i + 1)] * self.dims)
                for i in range(len(options["input"]))]
        return SimpleNamespace(data=list(reversed(data)))


class PresetTests(unittest.TestCase):
    def test_every_preset_satisfies_the_store_contract(self):
        for preset in PRESETS.values():
            fake = SimpleNamespace(key=preset.key, dimensions=preset.dimensions,
                                   embed_documents=lambda t: [], embed_query=lambda t: [])
            self.assertEqual(vectors.check_embedder(fake), (preset.key, preset.dimensions))

    def test_different_settings_never_share_a_key(self):
        settings = {}
        for p in PRESETS.values():
            settings.setdefault(p.key, set()).add((p.model, p.dimensions, p.query_prefix))
        for key, variants in settings.items():
            self.assertEqual(len(variants), 1, f"{key} names two different models")

    def test_api_presets_name_a_secret_and_an_https_endpoint(self):
        for p in PRESETS.values():
            if p.provider == "api":
                self.assertTrue(p.base_url.startswith("https://"), p.name)
                self.assertTrue(p.secret, p.name)


class ChoiceAndKeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="amber_embedder_")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.paths = resolve_paths(os.path.join(tmp.name, "home"))
        self.secrets = os.path.join(tmp.name, "secrets.json")

    def test_no_file_means_no_embedder_and_choices_round_trip(self):
        self.assertIsNone(read_choice(self.paths))
        write_choice(self.paths, "dashscope-v4",
                     "https://dashscope.aliyuncs.com/compatible-mode/v1")
        choice = read_choice(self.paths)
        self.assertEqual(choice.preset.name, "dashscope-v4")
        self.assertTrue(choice.base_url.startswith("https://dashscope.aliyuncs.com"))
        with self.assertRaises(ValueError):
            write_choice(self.paths, "no-such-model")

    def test_broken_or_insecure_settings_raise(self):
        os.makedirs(self.paths.home)
        target = os.path.join(self.paths.home, "memory_v2_embedder.json")
        for content in ("{oops", "[]", '{"preset": "local-bge-m3", "base_url": "http://x"}'):
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(content)
            with self.assertRaises(ValueError):
                read_choice(self.paths)

    def test_api_key_from_env_then_secrets_and_placeholders_are_absent(self):
        with open(self.secrets, "w", encoding="utf-8") as fh:
            json.dump({"dashscope": {"api_key": "sk-file"},
                       "siliconflow": {"api_key": "PASTE_KEY_HERE"}}, fh)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AMBER_DASHSCOPE_API_KEY", None)
            self.assertEqual(load_api_key("dashscope", secrets_path=self.secrets), "sk-file")
            os.environ["AMBER_DASHSCOPE_API_KEY"] = "sk-env"
            self.assertEqual(load_api_key("dashscope", secrets_path=self.secrets), "sk-env")
        self.assertEqual(load_api_key("siliconflow", secrets_path=self.secrets), "")
        self.assertEqual(load_api_key("gemini", secrets_path=self.secrets), "")

    def test_build_without_a_key_explains_and_never_shows_one(self):
        with open(self.secrets, "w", encoding="utf-8") as fh:
            json.dump({}, fh)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AMBER_DASHSCOPE_API_KEY", None)
            with self.assertRaises(ValueError) as ctx:
                build_embedder(EmbedderChoice(PRESETS["dashscope-v4"]),
                               secrets_path=self.secrets)
        self.assertIn("secrets.json", str(ctx.exception))

    def test_local_preset_builds_without_loading_anything(self):
        embedder = build_embedder(EmbedderChoice(PRESETS["local-qwen3-0.6b"]))
        self.assertIsInstance(embedder, LocalEmbedder)
        self.assertIsNone(embedder._model)


class ApiEmbedderTests(unittest.TestCase):
    def test_batches_keep_order_and_send_dimensions(self):
        preset = PRESETS["dashscope-v4"]  # 10 texts per call
        client = FakeClient(preset.dimensions)
        embedder = ApiEmbedder(preset, "unused", client=client)
        out = embedder.embed_documents([f"t{i}" for i in range(23)])
        self.assertEqual([len(c["input"]) for c in client.calls], [10, 10, 3])
        self.assertEqual(client.calls[0]["dimensions"], 1024)
        self.assertEqual(client.calls[0]["model"], "text-embedding-v4")
        # Reordered by index within each batch: first vector of each batch is 1.0.
        self.assertEqual([out[i][0] for i in (0, 9, 10, 22)], [1.0, 10.0, 1.0, 3.0])

    def test_a_missing_first_index_means_zero_and_a_bad_reply_is_refused(self):
        preset = PRESETS["gemini-embedding"]
        replies = [
            [SimpleNamespace(index=None, embedding=[1.0]), SimpleNamespace(index=1, embedding=[2.0])],
            [SimpleNamespace(index=None, embedding=[1.0]), SimpleNamespace(index=None, embedding=[2.0])],
        ]
        client = SimpleNamespace(embeddings=SimpleNamespace(
            create=lambda **options: SimpleNamespace(data=replies.pop(0))))
        embedder = ApiEmbedder(preset, "unused", client=client)
        self.assertEqual(embedder.embed_documents(["a", "b"]), [[1.0], [2.0]])
        with self.assertRaises(ValueError):
            embedder.embed_documents(["a", "b"])

    def test_queries_get_the_instruction_documents_do_not(self):
        preset = PRESETS["siliconflow-qwen3-8b"]
        client = FakeClient(preset.dimensions)
        embedder = ApiEmbedder(preset, "unused", client=client)
        embedder.embed_documents(["memory text"])
        embedder.embed_query("where does the owner live")
        self.assertEqual(client.calls[0]["input"], ["memory text"])
        self.assertTrue(client.calls[1]["input"][0].startswith("Instruct: "))
        self.assertTrue(client.calls[1]["input"][0].endswith("where does the owner live"))

    def test_wrong_provider_is_refused(self):
        with self.assertRaises(ValueError):
            ApiEmbedder(PRESETS["local-bge-m3"], "k", client=FakeClient(3))
        with self.assertRaises(ValueError):
            LocalEmbedder(PRESETS["dashscope-v4"])


class LocalEmbedderTests(unittest.TestCase):
    def test_a_missing_model_is_reported_not_downloaded(self):
        embedder = LocalEmbedder(PRESETS["local-bge-m3"],
                                 path=os.path.join(tempfile.gettempdir(), "no-such-model"))
        with self.assertRaises(FileNotFoundError):
            embedder.embed_query("hello")

    def test_queries_get_the_prefix_and_vectors_are_lists(self):
        class Rows(list):
            """Stands in for the numpy array encode() returns."""

            def tolist(self):
                return [row.tolist() for row in self]

        class Row(list):
            def tolist(self):
                return list(self)

        class FakeModel:
            def __init__(self):
                self.seen = []

            def encode(self, texts, **kwargs):
                self.seen.append((list(texts), kwargs.get("normalize_embeddings")))
                return Rows(Row([0.5] * 4) for _ in texts)

        embedder = LocalEmbedder(PRESETS["local-qwen3-0.6b"], path=".")
        embedder._model = FakeModel()
        self.assertEqual(embedder.embed_documents(["a", "b"]), [[0.5] * 4] * 2)
        self.assertEqual(embedder.embed_query("q"), [0.5] * 4)
        docs, queries = embedder._model.seen
        self.assertEqual(docs, (["a", "b"], True))
        self.assertTrue(queries[0][0].startswith("Instruct: "))


if __name__ == "__main__":
    unittest.main()
