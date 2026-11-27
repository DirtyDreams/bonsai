# bonsai

Kontrolka lokalnego `llama-server` (Ternary Bonsai 2 27B na GPU) w dolnym pasku Hermes Desktop: stan usługi, PID, port, model, czas działania, start/stop/restart. Bez narzędzi agentowych — wtyczka UI plus cienki backend.

## Instalacja

```sh
cp -r bonsai ~/.hermes/plugins/bonsai      # Linux/macOS
hermes plugins enable bonsai
```

Windows: `%USERPROFILE%\.hermes\plugins\bonsai`, potem `hermes plugins enable bonsai`.

## Ustawienia

`plugins.entries.bonsai.settings` w `config.yaml`: `unit` (domyślnie `bonsai.service`), `host`, `port`, `model`.

## Wsparcie systemów

| System | Status |
|---|---|
| Linux | pełne — `systemctl --user` |
| macOS | **best-effort** — `launchctl list` / `kickstart gui/<uid>/<label>`; agent musi istnieć w domenie GUI użytkownika |
| Windows | **best-effort** — `sc query` / `sc start` / `sc stop`; `MainPID` zostaje puste, stan opiera się na porcie i STATE |

Kryterium wsparcia, sprawdzane w CI na macierzy `ubuntu-latest` / `macos-latest` / `windows-latest`:

```sh
python verify/portability.py
```

Trzy kroki: moduł się importuje i eksportuje `register()`, router dashboardu powstaje, `status` odpowiada bez wyjątku. Reszta jest best-effort — panel może pokazać `unavailable`, gdy usługa nie istnieje.
