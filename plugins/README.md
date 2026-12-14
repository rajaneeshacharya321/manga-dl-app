# Plugins

Drop a .py file here to add a site - no rebuild needed. Restart Manga DL afterwards.
It must define SITE (one dict) or SITES (a list) with the same keys as an entry in sites.py:
id, name, domain, search_fn, chapter_list_fn, chapter_images_fn (optional: color, home_fn, adult).
Files starting with "_" are ignored; see _example.py.
A plugin can only use libraries that are inside the exe: requests, beautifulsoup4, lxml, flask and the standard library.
