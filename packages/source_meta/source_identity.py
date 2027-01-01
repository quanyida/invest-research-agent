"""Identity of a source, independent of the ID of a quoted fragment."""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit, urlunsplit


SOURCE_FIELDS = (
    "source_identity_version", "source_type", "source_document_title",
    "source_document_url", "source_provider", "source_interface", "source_link_kind",
    "source_query_sha256", "source_snapshot_sha256", "source_verification_contract",
    "file_sha256", "file_version", "file_location", "document_id", "source_row_index",
)
_FILE_TOOLS = {"grep", "read_file"}


def document_display_fields(evidence):
    """Expose only the governed document identifier, never a Workspace path."""
    reference = evidence.get("_file_reference")
    if (evidence.get("channel") == "mcp" and evidence.get("source_interface") == "read_document"
            and isinstance(reference, str) and re.fullmatch(r"doc_[a-f0-9]{64}", reference)):
        return {"document_id": reference}
    return {}


def digest(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_url(value, *, fragment=True):
    """Do not drop/reorder query data or conflate distinct SPA route fragments."""
    if not isinstance(value, str) or not value or re.search(r"\s", value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            return None
        port = url.port
        host = url.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if port is not None and (url.scheme, port) not in {("http", 80), ("https", 443)}:
            host += f":{port}"
        return urlunsplit((url.scheme, host, url.path or "/", url.query, url.fragment if fragment else ""))
    except ValueError:
        return None


def public_platform_source_links(evidence):
    """Legacy structured AKShare links were catalog examples, not verified subjects.

    Sanitize only the public projection, never the original raw/persisted proof.
    Canonical query-subject links from the platform may be reused; unmarked
    historic links and source_items fallbacks cannot become clickable references.
    """
    if not (evidence.get("channel") == "mcp" and evidence.get("source_kind") == "structured"
            and str(evidence.get("source_provider") or "").lower() == "akshare"
            and evidence.get("source_interface") != "read_document"):
        return evidence
    payload = dict(evidence)
    kind = payload.get("source_link_kind")
    verified = kind == "query_subject" or (kind == "source_article" and payload.get("source_type") == "web")
    url = canonical_url(payload.get("source_url")) if verified else None
    payload["source_url"] = url
    payload["source_link_kind"] = kind if url else None
    if "source_document_url" in payload:
        payload["source_document_url"] = None
    if isinstance(payload.get("source_items"), list):
        payload["source_items"] = [{**item, "url": url} if isinstance(item, dict) else item
                                   for item in payload["source_items"]]
    return payload


def identify_source(evidence, tool, channel, args, scope):
    """Attach known provenance; return a locator only if safe for exact reuse."""
    if evidence.get("evidence_type") == "calculation_receipt":
        return None
    if tool in _FILE_TOOLS and evidence.get("file_sha256"):
        reference = evidence.pop("_file_reference", None)
        sha = evidence["file_sha256"]
        version = evidence.get("file_version")
        url = canonical_url(evidence.get("source_document_url"), fragment=False)
        loc = evidence.get("file_location")
        if scope is None or not re.fullmatch(r"[0-9a-f]{64}", str(sha)) or type(version) is not int or version < 1:
            return None
        # File versions count revisions of a requested source; keep different URLs and
        # Workspace scopes separate. Without a URL, use the scoped file reference.
        origin = url or reference
        if not origin:
            return None
        evidence.update(source_document_url=url, source_type="file")
        identity = ["file", scope, origin, sha, version]
        locator = loc if isinstance(loc, dict) and loc else None
    elif (tool == "mcp__aktools__get_data" and evidence.get("source_provider") == "AKTools"
          and not canonical_url(evidence.get("source_url"))):
        interface = evidence.get("source_interface")
        query = digest(args)
        if not interface:
            return None
        evidence.update(source_type="api", source_query_sha256=query)
        identity = ["api", scope, "AKTools", interface, args.get("params") or {}]
        locator = ["response", query]
    elif (tool == "mcp__investment_data__read_document" and evidence.get("file_sha256")):
        reference = evidence.get("_file_reference")
        loc = evidence.get("file_location")
        if scope is None or not reference or not isinstance(loc, dict) or not loc:
            return None
        evidence.update(source_type="file")
        identity = ["file", scope, reference, evidence["file_sha256"], evidence.get("file_version")]
        locator = loc
    elif (tool.startswith("mcp__investment_data__") and evidence.get("source_id")
          and evidence.get("source_snapshot_sha256")):
        if evidence.get("source_link_kind") == "source_article" and canonical_url(evidence.get("source_url")):
            evidence.update(source_document_url=evidence["source_url"],
                            source_document_title=evidence.get("source_title"))
            identity = ["web", scope, canonical_url(evidence["source_url"])]
            locator = "document"
        else:
            evidence.setdefault("source_type","api")
            return ["source_projection", evidence.get("source_row_index"), evidence["source_snapshot_sha256"]]
    elif channel == "web" and canonical_url(evidence.get("source_url")):
        # An unsplit multi-source response does not belong to the first article.
        items = evidence.get("source_items") or []
        if len(items) > 1:
            return None
        url = canonical_url(evidence["source_url"])
        identity = ["web", url]
        evidence.update(source_type="web", source_document_url=evidence["source_url"])
        locator = evidence.get("locator") or "document"
    else:
        return None
    evidence.setdefault("source_document_title", evidence.get("source_title"))
    evidence.update(source_id="src_" + digest(identity), source_identity_version=1)
    return locator


def evidence_key(evidence, locator):
    # Do not deduplicate excerpts for which the unsliced raw payload is unknown.
    if locator is None or evidence.get("truncated"):
        return None
    text = evidence.get("raw_text")
    if not isinstance(text, str) or not text.strip():
        return None
    content = hashlib.sha256(text.encode("utf-8")).hexdigest()
    # Include the complete raw MCP snapshot, not just the retained prefix.
    return evidence["source_id"], digest(locator), content, evidence.get("source_snapshot_sha256")
