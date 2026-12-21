"""Tests for the authorized local-file discovery adapter (no network access)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.providers.authorized_file_import import AuthorizedFileImportAdapter
from app.providers.base_provider import ProviderSearchError, SearchRequest


def _search(adapter: AuthorizedFileImportAdapter, keyword: str, language: str = "en"):
    return list(adapter.search(SearchRequest(keyword=keyword, language=language)))


def test_adapter_declares_discovery_only_and_is_enabled():
    adapter = AuthorizedFileImportAdapter()
    assert adapter.provider_name == "authorized_file_import"
    assert adapter.source_type == "local_file"
    assert adapter.authorization_status == "authorized"
    assert adapter.is_enabled() is True
    assert adapter.supports("discover_accounts") is True
    for capability in ("read_account", "follow", "unfollow"):
        assert adapter.supports(capability) is False


def test_csv_search_parses_fields_and_matches_keyword(tmp_path):
    csv_path = tmp_path / "accounts.csv"
    csv_path.write_text(
        "username,display_name,bio,country,account_type,followers_count,following_count,"
        "profile_image_url,observed_at\n"
        '@Alice.FB,Alice,I FOLLOW BACK everyone,sa,business,"12,300",450,https://img/a.jpg,'
        "2026-12-01T10:00:00Z\n"
        "bob.coffee,Bob,coffee lover,EG,,100,,,\n"
        "carol_ar,كارول,فولو باك و تبادل المتابعة,SA,,1.5K,,\n",
        encoding="utf-8",
    )
    adapter = AuthorizedFileImportAdapter(csv_path)

    records = _search(adapter, "follow back")
    assert [record.username for record in records] == ["@Alice.FB"]
    record = records[0]
    assert record.display_name == "Alice"
    assert record.bio == "I FOLLOW BACK everyone"
    assert record.country == "sa"
    assert record.account_type == "business"
    assert record.followers_count == 12300
    assert record.following_count == 450
    assert record.profile_image_url == "https://img/a.jpg"
    assert record.observed_at == datetime(2026, 12, 1, 10, 0, 0)

    # Arabic keyword matching (including the diacritic/variant folding).
    arabic = _search(adapter, "فولو باك", "ar")
    assert [record.username for record in arabic] == ["carol_ar"]
    assert arabic[0].followers_count == 1500
    assert [record.username for record in _search(adapter, "تبادل المتابعة", "ar")] == ["carol_ar"]

    # Non-matching keyword yields nothing; no invented rows.
    assert _search(adapter, "follow me") == []
    # Keywords are matched against the profile text too (bio / display name / tags).
    assert [record.username for record in _search(adapter, "coffee")] == ["bob.coffee"]


def test_csv_utf8_bom_semicolon_and_quoted_values(tmp_path):
    csv_path = tmp_path / "semi.csv"
    csv_path.write_text(
        "username;display_name;bio;followers_count\n"
        "semi.user;Semi;Follow Back;1234\n"
        "other.user;Other;nothing;9\n",
        encoding="utf-8-sig",
    )
    records = _search(AuthorizedFileImportAdapter(csv_path), "follow back")
    assert [(r.username, r.display_name, r.followers_count) for r in records] == [
        ("semi.user", "Semi", 1234)
    ]


def test_json_wrapper_explicit_keyword_tags_and_arabic_folding(tmp_path):
    payload = {
        "accounts": [
            {
                "user_name": "explicit.kw",
                "nickname": "Explicit",
                "signature": "hello",
                "keyword": "Special Keyword",
                "is_business": "true",
                "followers": "2.5M",
            },
            {"handle": "@diacritics", "description": "فُولُو بَاك", "country_code": "AE"},
            {"username": "tagged.user", "bio": "hello", "tags": ["f4f", "exchange"]},
            {"username": "no.match", "bio": "nothing here"},
        ]
    }
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    adapter = AuthorizedFileImportAdapter(path)

    explicit = _search(adapter, "special keyword")
    assert [record.username for record in explicit] == ["explicit.kw"]
    assert explicit[0].account_type == "business"
    assert explicit[0].followers_count == 2_500_000

    arabic = _search(adapter, "فولو باك", "ar")
    assert [record.username for record in arabic] == ["@diacritics"]
    assert arabic[0].country == "AE"

    tagged = _search(adapter, "F4F")
    assert [record.username for record in tagged] == ["tagged.user"]

    assert _search(adapter, "does not exist") == []


def test_json_list_jsonl_and_plain_list_inputs(tmp_path):
    json_list = tmp_path / "list.json"
    json_list.write_text(
        json.dumps([{"username": "list.user", "bio": "Follow Exchange please"}]), encoding="utf-8"
    )
    assert [r.username for r in _search(AuthorizedFileImportAdapter(json_list), "Follow Exchange")] == [
        "list.user"
    ]

    jsonl = tmp_path / "rows.jsonl"
    jsonl.write_text(
        '{"username": "jsonl.user", "bio": "Mutual Follow"}\n\n'
        '{"username": "other.user", "bio": "nothing"}\n',
        encoding="utf-8",
    )
    assert [r.username for r in _search(AuthorizedFileImportAdapter(jsonl), "mutual follow")] == [
        "jsonl.user"
    ]


def test_field_parsing_edge_cases(tmp_path):
    path = tmp_path / "edge.csv"
    path.write_text(
        "username,display_name,bio,account_type,is_business,followers_count,following_count,observed_at\n"
        "edge.one,One,Follow Back,creator,,1,2,2026-12-20\n"
        "edge.two,Two,Follow Back,,true,not-a-number,-5,1700000000\n"
        "edge.three,Three,Follow Back,company,false,3.0,,\n",
        encoding="utf-8",
    )
    records = {
        record.username: record
        for record in _search(AuthorizedFileImportAdapter(path), "Follow Back")
    }
    assert set(records) == {"edge.one", "edge.two", "edge.three"}

    assert records["edge.one"].account_type == "personal"  # "creator" hint
    assert records["edge.one"].followers_count == 1
    assert records["edge.one"].following_count == 2
    assert records["edge.one"].observed_at == datetime(2026, 12, 20, 0, 0, 0)

    assert records["edge.two"].account_type == "business"  # is_business=true
    assert records["edge.two"].followers_count is None  # unparseable stays unknown
    assert records["edge.two"].following_count is None  # negative rejected
    assert records["edge.two"].observed_at == datetime.fromtimestamp(
        1700000000, tz=timezone.utc
    ).replace(tzinfo=None)

    assert records["edge.three"].account_type == "business"
    assert records["edge.three"].followers_count == 3
    assert records["edge.three"].following_count is None
    assert records["edge.three"].observed_at is None


def test_missing_path_and_file_errors(tmp_path):
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(), "follow back")
    assert excinfo.value.code == "file_not_selected"

    missing = tmp_path / "missing.csv"
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(missing), "follow back")
    assert excinfo.value.code == "file_not_found"

    directory = tmp_path / "folder.csv"
    directory.mkdir()
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(directory), "follow back")
    assert excinfo.value.code == "file_not_found"

    unsupported = tmp_path / "data.txt"
    unsupported.write_text("username\nfoo\n", encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(unsupported), "follow back")
    assert excinfo.value.code == "unsupported_format"


def test_structure_errors_are_reported_with_stable_codes(tmp_path):
    no_user_csv = tmp_path / "nouser.csv"
    no_user_csv.write_text("bio,followers_count\nFollow Back,10\n", encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(no_user_csv), "Follow Back")
    assert excinfo.value.code == "missing_username_column"

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(bad_json), "Follow Back")
    assert excinfo.value.code == "invalid_json"

    wrong_shape = tmp_path / "shape.json"
    wrong_shape.write_text('{"foo": 1}', encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(wrong_shape), "Follow Back")
    assert excinfo.value.code == "invalid_rows"

    strings_json = tmp_path / "strings.json"
    strings_json.write_text('["alice", "bob"]', encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(strings_json), "Follow Back")
    assert excinfo.value.code == "invalid_rows"

    no_user_json = tmp_path / "nouser.json"
    no_user_json.write_text('[{"bio": "Follow Back"}]', encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(no_user_json), "Follow Back")
    assert excinfo.value.code == "missing_username_column"

    bad_jsonl = tmp_path / "bad.jsonl"
    bad_jsonl.write_text('{"username": "ok", "bio": "x"}\nnot-json\n', encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(bad_jsonl), "x")
    assert excinfo.value.code == "invalid_json"

    scalar_jsonl = tmp_path / "scalar.jsonl"
    scalar_jsonl.write_text('"just a string"\n', encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(scalar_jsonl), "x")
    assert excinfo.value.code == "invalid_rows"


def test_empty_file_is_valid_but_empty_keyword_is_rejected(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    assert _search(AuthorizedFileImportAdapter(empty), "Follow Back") == []

    path = tmp_path / "kw.csv"
    path.write_text("username,bio\nalice,Follow Back\n", encoding="utf-8")
    with pytest.raises(ProviderSearchError) as excinfo:
        _search(AuthorizedFileImportAdapter(path), "   ")
    assert excinfo.value.code == "empty_keyword"


def test_file_is_parsed_once_until_it_changes_on_disk(tmp_path, monkeypatch):
    path = tmp_path / "cache.csv"
    path.write_text("username,bio\nalice,Follow Back\n", encoding="utf-8")
    adapter = AuthorizedFileImportAdapter(path)

    calls = {"count": 0}
    original = adapter._read_file

    def counting_read(file_path, suffix):
        calls["count"] += 1
        return original(file_path, suffix)

    monkeypatch.setattr(adapter, "_read_file", counting_read)

    assert [r.username for r in _search(adapter, "Follow Back")] == ["alice"]
    assert _search(adapter, "F4F") == []
    assert calls["count"] == 1  # second keyword used the cached rows

    # Replacing the file content invalidates the cache (size changes).
    path.write_text("username,bio\nnew.user,F4F candidate\n", encoding="utf-8")
    assert [r.username for r in _search(adapter, "F4F")] == ["new.user"]
    assert calls["count"] == 2
