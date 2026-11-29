# Working on Perron — standing conventions

These are not suggestions. Every session, human or agent, follows them.

## Every finished task ends with three artifacts

1. `summaries/YYYY-MM-DD-<slug>.md` — what ran, what came out (table), **what is not proven**
2. `summaries/YYYY-MM-DD-<slug>.txt` — the exact narration (numbers spelled as spoken,
   no paths read literally, under ~3 minutes, always the honest part)
3. the audio: `bash scripts/audio-summary.sh summaries/<slug>.txt`
   (Kokoro, voice `af_heart`; it opens the player itself — `PLAY=0` to skip)

No task is "done" without the audio. If it is a small task, still do it.

## After every task

* `rsync -a --exclude='.pio' --exclude='.venv' --exclude='wifi_dev.h' \
  --exclude='__pycache__' --exclude='*.db' --exclude='loop-logs' ./ \
  "$HOME/Documents/Obsidian/Vault101 _klol/200 HomeLab/Perron/"`
  so the notebook can continue.
* commit; the subject is one short line, the body says why.

## Gates that must stay green

* `.venv/bin/python -m pytest` — 460+ tests, no network in tests
* nothing in `deploy/`, `firmware/`, `migrations/` changes without a human asking
* new endpoints: `_owned_device` + `_check_csrf`, always

## Out of scope, forever

* the media disks (`/run/media/**`, `Media`, `Games`) and `~/Documents` outside the vault
* mailing secrets, keys, or anything under `~/.config/*key*` to a model
* deploying or pushing anywhere without an explicit instruction
