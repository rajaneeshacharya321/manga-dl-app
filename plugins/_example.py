"""
Example plugin (ignored because the file name starts with "_").
Copy it, rename it (e.g. mysite.py) and edit. For a WordPress "Madara" theme site,
only BASE and the names are needed; other site types need their own search/chapter functions.
"""
import madara

BASE = "https://example-madara-site.com"

SITE = {
    "id": "examplesite",            # unique, lowercase
    "name": "Example Site",
    "domain": "example-madara-site.com",
    "color": "#e0553f",             # optional tile colour
    "search_fn": lambda query, session=None, promote_alt_titles=False: madara.smart_search(
        BASE, query, session=session, promote_alt_titles=promote_alt_titles),
    "chapter_list_fn": madara.get_chapter_list,
    "chapter_images_fn": madara.get_chapter_image_urls,
    "home_fn": lambda page=1, session=None: madara.get_home_listing(BASE, page=page, session=session),
}
