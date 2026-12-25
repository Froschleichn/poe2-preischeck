# PoE2 Preischeck

1. `Preischeck starten.bat` doppelklicken. Ein kleines Fenster zeigt „Bereit“.
2. In Path of Exile 2 die Maus über ein Item halten und **Alt+D** drücken.
3. Direkt suchen: **Alt+F** im Spiel oder „Item suchen“ im Programmfenster. Namen tippen, Enter.
   Bei Basen und Klassen wie „Rings (alle)“ danach Mods dazusuchen, z. B. `life 80`, dann „Suchen“.
4. Schließen: Esc, × oder ein Klick daneben.

Minimieren legt das Fenster als Symbol neben die Uhr (Tray). Klick darauf öffnet es wieder, Rechtsklick zeigt
„Öffnen“, „Item suchen“ und „Beenden“. Windows versteckt neue Symbole oft hinter dem Pfeil ^. Schließen (×) beendet das Tool.

## Was angezeigt wird

Preise stehen in der größten Währung, bei der mindestens 1 herauskommt: Divine, sonst Chaos, sonst Exalted.

- **Währung, Runen, Essenzen, Omen usw.:** Marktpreis von poe.ninja, auch für den ganzen Stapel.
- **Uniques:** Marktpreis von poe.ninja und die günstigsten Angebote der Trade-Seite.
  Rolls in den obersten 10 % ihres Bereichs sind automatisch angehakt.
- **Seltene und magische Items, Basen, Waystones, Gems:** die günstigsten Angebote für ähnliche Items.
  Bei zu wenigen Treffern lockert das Tool die Suche und schreibt dazu, wie viele Werte passen müssen.

Häkchen und Mindestwerte lassen sich ändern (− / + oder Mausrad), danach „Suchen“.
Preise seltener Items sind Schätzungen aus Angeboten, keine Verkaufspreise.

## Einstellungen (`config.json`, danach neu starten)

| Eintrag | Bedeutung |
|---|---|
| `hotkey` | z. B. `alt+d`, `ctrl+shift+e`, `f7` |
| `suche_hotkey` | Taste für die Direktsuche, Standard `alt+f` |
| `liga` | `auto` = aktuelle Softcore-Liga, sonst genauer Name, z. B. `HC Conquerors of Wraeclast` |
| `toleranz` | 0.9 = Mindestwerte bei 90 % deines Items |
| `maxroll` | 0.9 = bei Uniques Rolls in den obersten 10 % automatisch anhaken |
| `angebote` | `securable` = Sofortkauf, `available` = zusätzlich persönlicher Handel |

## Gut zu wissen

- Das Spiel muss auf Englisch und im Fenster oder randlosen Fenster laufen.
- Der Hotkey gilt nur, solange PoE 2 im Vordergrund ist.
- Läuft das Spiel als Administrator, muss auch das Tool als Administrator laufen.
- Die Trade-Seite begrenzt Suchen pro Internetanschluss. Andere Overlays und der Browser zählen mit.
- Pro Tastendruck sendet das Tool dem Spiel ein einziges Strg+Alt+C (Item kopieren), sonst nichts.
- Fehler stehen in `fehler.log`.
