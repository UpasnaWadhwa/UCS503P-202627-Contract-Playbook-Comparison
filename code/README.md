# Contract Playbook Comparison System

The `code/` directory contains the end-to-end local demo. Its stable handoff interfaces are `Chunk`, `RetrievalResult`, and `ContractReport` in `common/schemas.py`.

## What it does

1. Extracts text from PDF, TXT, or Markdown contracts. Text PDFs retain page markers; scanned PDFs require OCR before upload.
2. Splits extracted content into clause-friendly chunks and keeps character offsets, source names, and available page/section information. Short contracts are split on blank-line paragraph boundaries instead of being kept as one document-wide chunk.
3. Retrieves candidate chunks with local sentence-transformer embeddings blended with BM25 term matching. If the embedding model cannot load, BM25 remains available and Ollama is not involved in extraction or retrieval.
4. Sends the complete top-k retrieved context for a clause to the local Ollama model when enabled. Match/deviation responses must include a verbatim quote that is validated against the retrieved source. If Ollama is uncertain, narrow rule checks can resolve exact repeated positions, explicit quantity or governing-law conflicts, a fixed-currency liability cap against a fee-based playbook cap, and an explicit denial of an approved automatic-renewal requirement. Other uncertain clause types remain `REVIEW_REQUIRED`.
5. Produces a structured report with the verdict, analysis method, retrieval score, cited source text, risk, and recommendation; the same result powers the dashboard and CSV/PDF exports.

The interactive app accepts PDF/TXT/MD contracts and a JSON playbook. The playbook must be an array of objects with `clause_type`, `query_text`, and `standard_position`; `risk_level` and `risk_if_deviated` are optional. Example:

```json
[
  {
    "clause_type": "Termination Notice",
    "query_text": "Either party may terminate with prior written notice.",
    "standard_position": "Either party may terminate with 30 days prior written notice.",
    "risk_level": "MEDIUM"
  }
]
```

## Windows setup

Use Python 3.11. From this `code/` directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Install [Ollama for Windows](https://ollama.com/download/windows), then pull a practical local chat model:

```powershell
ollama pull qwen2.5:3b
ollama list
```

Ollama normally runs as a local Windows service. The default is `http://127.0.0.1:11434` and the configured chat model is `qwen2.5:3b`. The embedding model is `sentence-transformers/all-MiniLM-L6-v2`; it is downloaded on first use and run locally. Chat and embeddings use separate models. Contract text is sent only to loopback Ollama or an explicitly allow-listed private Compose service; no hosted LLM is used. Set `CONTRACT_USE_LOCAL_EMBEDDINGS=false` to use BM25 only. Confirm the model's license before redistributing it.

The application loads `.env` from the `code/` directory at startup. Edit that file to configure models and retrieval; alternatively set environment variables in the PowerShell session before launch.

## Run

```powershell
streamlit run reporting/app.py
```

For a containerized local deployment from the repository root, use the reporting checkout's Compose stack:

```powershell
docker compose -f compose.yaml up --build
```

It starts the app, Chroma, and Ollama, then downloads the configured chat model. The app is published on
`http://localhost:8501` and binds to loopback by default. Set `APP_PORT` or `OLLAMA_MODEL` in the shell to
override those defaults. To stop the stack, run `docker compose -f compose.yaml down`; add `-v` only when
you intentionally want to delete the local Chroma and Ollama model volumes.

Upload a contract and optional JSON playbook, or choose one of the bundled synthetic contracts and sample playbook. When the configured Ollama model is available, local LLM analysis is selected by default. If Ollama is unavailable, rule mode only decides supported quantity or governing-law comparisons; other positions are marked `REVIEW_REQUIRED`. A low retrieval score is marked `MISSING` meaning “not located,” not proof the contract omits the clause. Review every citation; this is a decision-support tool, not legal advice.

CLI and evaluation commands:

```powershell
python main.py --contract data/synthetic/contracts/contract_01.txt
python -m comparison.evaluation
pytest -q
```

## CUAD v1 retrieval benchmark

The project uses the official Contract Understanding Atticus Dataset (CUAD) v1
only for retrieval evaluation. It does not train, fine-tune, or supply examples
to the comparison model. CUAD is distributed under CC BY 4.0; cite The Atticus
Project and the CUAD paper when using or publishing benchmark results. The
105.9 MB archive is deliberately kept out of Git. Download and checksum-verify
it from the official Zenodo record with:

```powershell
python -m scripts.download_cuad
```

The adapter reads the official SQuAD-style `train_separate_questions.json` and
`test.json` files. Category support is counted only on train; retrieval metrics
are computed on the untouched official test split. CUAD labels identify clause
spans; they do **not** label whether a clause matches a particular organization's
playbook.

```powershell
python -m comparison.evaluation --dataset cuad --split test --mode hybrid --top-k 4 `
  --categories "Termination For Convenience" "Cap on Liability" `
  "Notice Period To Terminate Renewal" "Governing Law" "Anti-Assignment" "Audit Rights" `
  --output output/cuad_recall_at_4.json
python -m comparison.evaluation --dataset cuad --split test --mode bm25 --top-k 4
python -m comparison.evaluation --dataset cuad --split test --mode semantic --top-k 4
```

The three retrieval modes support the planned hybrid-vs-baseline ablation. The
semantic run requires the configured sentence-transformer model to be available
locally. Evaluation JSON records the dataset split, category support, per-category
Recall@k/MRR, and aggregate metrics. Do not tune prompts, thresholds, or category
selection against the held-out test results.

## Retrieval and limitations

- Text PDFs, TXT, and Markdown are supported. Images and scanned PDFs do not receive OCR.
- PDF page references are retained. DOCX is not currently supported.
- Retrieval is in-memory per comparison; no contract store or external vector database is required.
- Ollama decisions require a validated quote from a retrieved chunk. Rule mode is deliberately limited; unsupported comparisons are marked `REVIEW_REQUIRED`. A low retrieval score means not located, not a confirmed omission.
- The bundled contracts and labels are synthetic and are used for deterministic smoke tests. CUAD is a separate, explicitly downloaded benchmark for retrieval-span evaluation.
- The CUAD dataset has not been downloaded in this workspace, so only adapter/metric unit tests have run; the benchmark itself still needs to be executed locally.
- Ollama live inference needs to be checked on the target machine after installing Ollama and pulling the configured model.
