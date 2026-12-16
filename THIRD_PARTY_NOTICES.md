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

This project also uses the optional pypdf library:

  pypdf
  https://github.com/py-pdf/pypdf
  Copyright 2006-2008 Mathieu Fenniak and contributors
  License: BSD 3-Clause
  Installed through the optional `documents` dependency group.
  The library is used only to extract selectable text and metadata from public PDFs.
  A copy of its license is provided in licenses/pypdf-BSD-3-Clause.txt.

The QMD command-line application is an external optional runtime dependency:

  QMD (Query Markdown Documents)
  https://github.com/tobi/qmd
  Copyright 2024-2026 Tobi Lutke
  License: MIT
  Alice invokes the separately installed QMD CLI; QMD source code is not bundled here.
  A copy of its license is provided in licenses/QMD-MIT.txt.


This project also adapts the document-to-action-items skill from:

  Hermes Agent (NousResearch)
  https://github.com/NousResearch/hermes-agent
  Original file: skills/productivity/document-to-action-items/SKILL.md
  Copyright 2026 NousResearch Hermes Agent contributors
  License: MIT
  Alice's adaptation is located at skills/document-to-action-items/SKILL.md and
  adds Alice-specific source readers, privacy boundaries, Nextcloud approval,
  and read-back verification.
  A copy of the MIT license is provided in licenses/Hermes-document-to-action-items-MIT.txt.

Office document extraction dependencies:
  python-docx — https://github.com/python-openxml/python-docx (MIT)
  openpyxl — https://foss.heptapod.net/openpyxl/openpyxl (MIT)
  python-pptx — https://github.com/scanny/python-pptx (MIT)
  These packages are optional dependencies in the "documents" extra and are
  used only to extract text from modern Office formats.

RSS and Atom feed parsing:
  feedparser — https://github.com/kurtmckee/feedparser
  Copyright 2004-2008 Mark Pilgrim; 2010-2026 Kurt McKee and contributors
  License: BSD 2-Clause
  Installed through the optional `feeds` dependency group.
  Alice fetches feed bytes with its own HTTP client and passes the bounded
  response to feedparser; feedparser does not perform network requests here.


YouTube transcript extraction:
  youtube-transcript-api — https://github.com/jdepoix/youtube-transcript-api
  Author/maintainer: Jonas Depoix
  License: MIT
  Installed through the optional `youtube` dependency group.
  Alice uses it to retrieve publicly available YouTube caption tracks. It uses
  YouTube's undocumented web-client transcript interface and may stop working
  or be blocked by YouTube. Alice does not download video/audio or bypass
  restrictions. A copy of the MIT license is provided in
  licenses/youtube-transcript-api-MIT.txt.
