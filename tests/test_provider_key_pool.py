import tempfile
import unittest
from pathlib import Path

from local_proxy.codex import load_local_proxy_providers
from local_proxy.core import ProviderRouter, ProxyProvider
from local_proxy.provider_catalog import ProviderCatalog


class ProviderKeyCatalogTests(unittest.TestCase):
    def test_legacy_key_migrates_and_multiple_keys_are_masked_and_ordered(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            catalog = ProviderCatalog(Path(directory) / "providers.sqlite3")
            catalog.initialize()
            provider = catalog.create_from_payload({
                "name": "Relay",
                "base_url": "https://relay.example.test/v1",
                "api_key": "legacy-secret",
            })

            added = catalog.add_api_keys(provider.provider_id, [
                {"value": "second-secret", "label": "备用 1"},
                "third-secret",
            ])
            self.assertEqual(len(added), 3)
            self.assertEqual(added[0]["masked"], "••••••••cret")
            self.assertEqual(added[1]["label"], "备用 1")
            self.assertTrue(added[0]["primary"])
            self.assertNotIn("second-secret", str(added))

            moved = catalog.set_primary_api_key(provider.provider_id, added[2]["id"])
            self.assertTrue(moved[0]["primary"])
            self.assertEqual(catalog.reveal_api_key(provider.provider_id, moved[0]["id"]), "third-secret")

            loaded = load_local_proxy_providers(catalog)[0]
            self.assertEqual(loaded.credentials, ("third-secret", "legacy-secret", "second-secret"))
            removed = catalog.remove_api_key(provider.provider_id, moved[1]["id"])
            self.assertEqual(len(removed), 2)


    def test_editor_saves_draft_and_rejects_stale_order(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = ProviderCatalog(Path(directory) / "providers.sqlite3")
            catalog.initialize()
            fields = {"name": "Example", "base_url": "https://example.test/v1"}
            record = catalog.create_from_payload(dict(fields, key_draft={"original": [], "keep": [], "add": ["alpha", "beta", "beta"]}))
            ids = [item["id"] for item in catalog.list_api_keys(record.provider_id)]
            draft = {"original": ids, "keep": ids[::-1], "add": ["gamma"]}
            catalog.update_from_payload(record.provider_id, dict(fields, key_draft=draft))
            self.assertEqual(load_local_proxy_providers(catalog)[0].credentials, ("beta", "alpha", "gamma"))
            with self.assertRaises(ValueError):
                catalog.update_from_payload(record.provider_id, dict(fields, name="Wrong", key_draft=draft))
            self.assertEqual(catalog.get_record(record.provider_id).name, "Example")
            current = [item["id"] for item in catalog.list_api_keys(record.provider_id)]
            catalog.update_from_payload(record.provider_id, dict(fields, key_draft={"original": current, "keep": [], "add": []}))
            self.assertEqual(catalog.list_api_keys(record.provider_id), [])


    def test_editor_interleaves_keys_and_validates_complete_order_before_save(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = ProviderCatalog(Path(directory) / "providers.sqlite3")
            catalog.initialize()
            fields = {"name": "Example", "base_url": "https://example.test/v1"}
            record = catalog.create_from_payload(dict(fields, api_key="first"))
            ids = [item["id"] for item in catalog.list_api_keys(record.provider_id)]
            draft = {"original": ids, "keep": ids, "add": ["second", "third"]}
            for order in ([0, 1], [1, 1, 0], [0, 1, 3], [-1, 1, 2], [False, 1, 2], None, "012"):
                with self.subTest(order=order), self.assertRaisesRegex(ValueError, "顺序"):
                    catalog.update_from_payload(record.provider_id, dict(fields, key_draft=dict(draft, order=order)))
            self.assertEqual(load_local_proxy_providers(catalog)[0].credentials, ("first",))
            draft["order"] = [2, 0, 1]
            catalog.update_from_payload(record.provider_id, dict(fields, key_draft=draft))
            self.assertEqual(load_local_proxy_providers(catalog)[0].credentials, ("third", "first", "second"))
            self.assertEqual(catalog.list_api_keys(record.provider_id)[1]["id"], ids[0])


class ProviderKeyRouterTests(unittest.TestCase):
    def test_retry_advances_keys_before_backup_provider(self) -> None:
        selected = ProxyProvider(
            "selected", "Selected", "https://selected.example.test/v1", True,
            api_key="key-a", api_keys=("key-a", "key-b"),
        )
        backup = ProxyProvider(
            "backup", "Backup", "https://backup.example.test/v1", False,
            api_key="backup-key",
        )
        router = ProviderRouter((selected, backup), backup_provider_ids=("backup",))
        snapshot = router.begin_request(failover_enabled=True)

        snapshot, changed = router.route_retry_to_backup(
            snapshot, attempts_on_provider=2, max_attempts_per_provider=2,
        )
        self.assertTrue(changed)
        self.assertEqual(snapshot.provider.provider_id, "selected")
        self.assertEqual(snapshot.provider.api_key, "key-b")
        self.assertEqual(snapshot.credential_index, 1)

        snapshot, changed = router.route_retry_to_backup(
            snapshot, attempts_on_provider=2, max_attempts_per_provider=2,
        )
        self.assertTrue(changed)
        self.assertEqual(snapshot.provider.provider_id, "backup")
        self.assertEqual(snapshot.provider.api_key, "backup-key")
        self.assertEqual(snapshot.credential_index, 0)


if __name__ == "__main__":
    unittest.main()
