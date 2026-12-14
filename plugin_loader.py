"""
Loads extra site scrapers from a folder (plugins/) so you can add sites
without rebuilding the exe. See plugins/README.md.

A plugin is a .py file that defines SITE (one dict) or SITES (a list of dicts)
shaped like an entry in sites.py. Files starting with "_" are ignored.

A plugin whose id or domain matches a site that is ALREADY registered:
  - a hand-verified site (mangatop, manhwatop, asurascans, hentai20, an earlier plugin):
    skipped, as before, the plugin never overrides those;
  - a Kotatsu-imported site (sites.py marks it "verified": False, it only has the generic
    method_resolve scraper): the plugin REPLACES its scraper functions (search_fn,
    chapter_list_fn, chapter_images_fn and, when the plugin has one, home_fn). The registered
    id, name, colour and adult flag stay, so favourites, hidden-site settings and site health
    keep pointing at the same site. Domains are compared without a leading "www.".
Before this, such a plugin was always skipped, so a plugin written for one of the registered
sites never ran (only plugins for domains sites.py did not have were loaded).
"""
import importlib.util
import os
import traceback

REQUIRED = ("id", "name", "domain", "search_fn", "chapter_list_fn", "chapter_images_fn")
REPLACEABLE = ("search_fn", "chapter_list_fn", "chapter_images_fn", "home_fn")


def _bare(domain):
    d = (domain or "").strip().lower()
    return d[4:] if d.startswith("www.") else d


def _find_registered(sites, entry):
    """The already registered site this plugin entry collides with (by id first, then by domain), or None."""
    hit = sites.SITES_BY_ID.get(entry["id"])
    if hit is not None:
        return hit
    want = _bare(entry["domain"])
    for s in sites.SITES:
        if _bare(s.get("domain")) == want:
            return s
    return None


def load_plugins(folder, log=print):
    loaded = []
    if not os.path.isdir(folder):
        return loaded
    import sites
    for fn in sorted(os.listdir(folder)):
        if not fn.endswith(".py") or fn.startswith("_"):
            continue
        path = os.path.join(folder, fn)
        try:
            spec = importlib.util.spec_from_file_location("plugin_" + fn[:-3], path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            entries = list(getattr(mod, "SITES", None) or [])
            if hasattr(mod, "SITE"):
                entries.append(mod.SITE)
            if not entries:
                log("plugin %s: no SITE / SITES defined - skipped" % fn)
                continue
            for e in entries:
                missing = [k for k in REQUIRED if not e.get(k)]
                if missing:
                    log("plugin %s: missing %s - skipped" % (fn, ", ".join(missing)))
                    continue
                existing = _find_registered(sites, e)
                if existing is not None:
                    if existing.get("verified", True):
                        log("plugin %s: id or domain already used by a verified site (%s) - skipped"
                            % (fn, existing["id"]))
                        continue
                    for key in REPLACEABLE:
                        if e.get(key):
                            existing[key] = e[key]
                    existing["verified"] = True        # health is recorded by server.py again, not by method_resolve
                    existing["plugin"] = fn
                    sites.ALLOWED_THUMBNAIL_DOMAINS.add(e["domain"])
                    loaded.append(existing["id"])
                    log("plugin %s: replaced the generic scraper of site %s (%s)"
                        % (fn, existing["id"], existing.get("domain")))
                    continue
                e.setdefault("color", "#6c5ce7")
                e.setdefault("adult", False)
                sites.SITES.append(e)
                sites.SITES_BY_ID[e["id"]] = e
                sites.ALLOWED_THUMBNAIL_DOMAINS.add(e["domain"])
                loaded.append(e["id"])
                log("plugin %s: added site %s" % (fn, e["name"]))
        except Exception:
            log("plugin %s failed to load:\n%s" % (fn, traceback.format_exc()))
    return loaded
