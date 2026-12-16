# QMD local document search

Alice can search and retrieve passages from local Markdown collections through the QMD CLI.

## Install

Install Node.js using the server's supported package manager, then install QMD:

```bash
npm install -g @tobilu/qmd
qmd --version
```

If the executable is not on Alice's service PATH, set `ALICE_QMD_BIN` in the private environment file to its absolute path.

## Add only the folders Alice is allowed to search

Run the setup commands as the same Unix account that runs alice.service, so QMD's configuration and index are visible to Alice. Choose explicit directories; do not index the whole home directory, Nextcloud data directory, credentials, or application state.

```bash
qmd collection add /absolute/path/to/approved/markdown --name notes
qmd collection list
qmd update
```

QMD's default collection pattern targets Markdown files. Add a narrower or broader pattern only when the directory contents have been reviewed.

## Resource-conscious mode

Alice initially uses only `qmd search --format json` (BM25 keyword search) and `qmd get` for retrieval. These do not require QMD embedding, query-expansion, or reranking models.

Do not run `qmd embed`, `qmd vsearch`, or model-backed `qmd query` as part of initial setup. Those features can download models and consume GPU/RAM. They can be evaluated separately after measuring the server.

## How Alice uses it

1. `search_local_documents` returns up to 10 small result records.
2. Alice selects relevant docids or `qmd://` references.
3. `read_local_document` retrieves at most 120 lines and 12,000 characters.
4. Alice answers from the retrieved passages and identifies their document references.

The integration rejects arbitrary filesystem paths, bounds command time and output, and invokes the CLI without a shell.

## Maintenance

After approved Markdown files change, refresh the index manually:

```bash
qmd update
qmd status
```

Index updates are intentionally not triggered automatically by Alice. They mutate local index state and may be expensive.
