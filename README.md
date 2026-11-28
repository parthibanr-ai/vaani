# Vaani

Voice agent for field and plant teams: ask in Hindi/Tamil/English mix, get a cited answer,
act after a spoken yes. Sample data and **mock** ticketing, stock and record systems.

## Run locally

    export PATH="$HOME/.local/bin:$PATH"
    uv venv --python 3.13 .venv
    uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
    cp .env.example .env        # then set GEMINI_API_KEY and ACCESS_CODE
    .venv/bin/uvicorn app.main:app --reload

Open http://localhost:8000. The microphone works on localhost or HTTPS only.

## Test

    .venv/bin/python -m pytest
    .venv/bin/python -m scripts.smoke_live                 # real Live API, typed question

Spoken test files (synthetic voices; also test with real people):

    say -v Lekha -o data/hi.wav --data-format=LEI16@16000 "पंप तीन का सील लीक हो रहा है, क्या करें?"
    say -v Vani  -o data/ta.wav --data-format=LEI16@16000 "பம்ப் மூன்றில் சீல் லீக் ஆகிறது, என்ன செய்ய வேண்டும்?"
    .venv/bin/python -m scripts.smoke_live data/hi.wav
    .venv/bin/python -m scripts.smoke_live data/ta.wav

## Knowledge providers

- `KNOWLEDGE_PROVIDER=local`: keyword search over `data/knowledge`. For development and fallback.
- `KNOWLEDGE_PROVIDER=gemini_enterprise`: Discovery Engine search app over a Cloud Storage data
  store. Works without a Gemini Enterprise subscription; a licensed Gemini Enterprise app is not
  tested. Setup:

      python -m scripts.export_for_ge
      gcloud storage cp data/ge_upload/*.txt gs://<project>-knowledge/
      python -m scripts.setup_search      # then set GE_ENGINE_ID=vaani-search

## Limits of this prototype

- Demo login: anyone with the access code can pick any role. Real use needs real identity.
- `STORE=memory` forgets everything on restart.
