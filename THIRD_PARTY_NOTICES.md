Third-party component notice

This project includes an adaptation of the web search implementation from:

  OpenJarvis
  https://github.com/open-jarvis/OpenJarvis
  Original file: src/openjarvis/tools/web_search.py
  Copyright 2025 The OpenJarvis Authors

The adapted implementation is located at alice/web_search.py. It has been
modified to use Alice's async tool interface, provider configuration, result
shape, and URL-fetching safeguards.

The original component is licensed under the Apache License, Version 2.0.
A copy is provided in licenses/OpenJarvis-Apache-2.0.txt.

This project also uses the optional Scrapling HTML parsing library:

  Scrapling
  https://github.com/D4Vinci/Scrapling
  Copyright 2024 Karim Shoair
  License: BSD 3-Clause
  Installed through the optional `scraping` dependency group.
  The library is used to extract readable main-page text from fetched HTML.
  A copy of its license is provided in licenses/Scrapling-BSD-3-Clause.txt.
