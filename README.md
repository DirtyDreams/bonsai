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
| Linux | pełne — usługa przez `systemctl --user` |
| macOS | **best-effort** — brak warstwy launchd; panel pokaże stan „unavailable” |
| Windows | **best-effort** — brak warstwy usług Windows; panel pokaże stan „unavailable” |

Kryterium wsparcia: moduł importuje się i serwer wtyczki startuje. Reszta jest best-effort.
