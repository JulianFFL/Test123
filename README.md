# KI-Slicer

Du ziehst ein Modell in den Browser und schreibst, was dir wichtig ist, zum Beispiel
„muss stabil sein“, „soll schick aussehen“ oder „ohne Support“. Claude stellt dann
OrcaSlicer passend ein. Wenn es dem Teil hilft, wird zusätzlich **nicht-planar** gedruckt.

Unterstützte Drucker: **Anycubic Kobra S1** und **Anycubic Kobra 3 V2** (jeweils mit 0,4-mm-Düse).

## Was es kann

| Modus | Wofür | Wie |
|---|---|---|
| **Glatte Oberseiten** (`smooth_top`) | Optik bei Kuppeln, runden Deckeln, Griffen | Die Oberseiten-Linien folgen in Z der echten Modellform. Dadurch verschwinden die Treppenstufen. Das wirkt bei flachen Neigungen bis etwa 35°. |
| **Konisch** (`conical`) | Überhänge ohne Support | Das Modell wird verzerrt, normal gesliced und danach auf Kegelschichten zurückgerechnet. Überhänge werden dadurch um den Kegelwinkel entschärft. Beispiel: Ein Überhang von 60° wird mit einem 17°-Kegel zu 43° und lässt sich ohne Support drucken. |
| normal | alles andere | Nur die Einstellungen kommen von der KI. |

Nach jedem nicht-planaren Durchlauf prüft das Programm, ob der Druckkopf gegen bereits
gedrucktes Material fahren würde.

## Installation (Windows)

1. `KI-Slicer-Installer.bat` herunterladen und doppelklicken. Windows fragt evtl. „Trotzdem ausführen?“.
2. Der Installer richtet alles ein:
   - Python 3.12 und OrcaSlicer, falls sie noch fehlen (über winget)
   - den KI-Slicer selbst in `%LOCALAPPDATA%\KI-Slicer`
   - das Desktop-Symbol **KI-Slicer**
3. Der Browser öffnet sich mit den Einstellungen. Unter **KI für die Einstellungen** auf
   **Installieren** klicken (falls Claude Code fehlt), im Browser mit deinem Claude-Konto anmelden,
   dann **Testen**. Die KI-Einstellungen laufen damit über dein **Claude-Abo (Pro/Max)**, ohne Extrakosten.
   Alternativ geht ein API-Key (separat abgerechnet) oder „nur Regeln“ ohne KI.

Ab dann startest du alles nur noch über das Desktop-Symbol. Ein Konsolenfenster gibt es nicht.
Zum Beenden klickst du unten links auf **Beenden**.

**Updates kommen automatisch:** Bei jedem Start schaut der KI-Slicer auf GitHub (`JulianFFL/Test123`, Branch `ki-slicer`)
nach einer neuen Version und spielt sie ein. Läuft er gerade, erscheint oben ein Hinweis
„Jetzt installieren“. Dein Key, der Cloud-Token und deine Einstellungen bleiben dabei erhalten
(`%LOCALAPPDATA%\KI-Slicer\data`).

Zum Deinstallieren startest du `%LOCALAPPDATA%\KI-Slicer\Deinstallieren.bat`.

Unter Linux geht es auch: `./start.sh` und dann http://localhost:8765 aufrufen.

## G-Code zum Drucker bringen (ohne Firmware-Änderung)

Nach dem Slicen hast du drei Möglichkeiten:

1. **☁ In Cloud hochladen** (offiziell, immer zuverlässig): Der G-Code wird mit sprechendem Namen
   (z. B. `Frontkappe_PETG_0.16mm_konisch.gcode`) unter `Dokumente\KI-Slicer` gespeichert.
   Der Explorer zeigt die Datei, und die Anycubic-Cloud-Seite öffnet sich. Du ziehst die Datei nur
   noch rüber und startest den Druck in der App bzw. auf der Seite. Ein Vorschaubild wird automatisch eingebaut.
2. **Jetzt drucken** (ein Klick, inoffiziell): Lädt den G-Code direkt in deine Anycubic Cloud und startet
   den Druck. Dafür einmal oben rechts auf **☁ Cloud** klicken und das Konto verbinden:
   - **A, automatisch:** Wenn Anycubic Slicer Next auf dem PC angemeldet ist, holt der KI-Slicer den
     Token aus dessen Logdateien (`%AppData%\AnycubicSlicerNext\log`). Neuere Slicer-Versionen
     schreiben ihn evtl. nicht mehr dorthin, dann nimm B.
   - **B, Web-Token:** cloud-universe.anycubic.com öffnen, anmelden, F12 → Konsole →
     `localStorage["XX-Token"]` eingeben und den Wert einfügen.

   Vor jedem Start musst du bestätigen, dass das Druckbett frei ist. Bei einer ACE wählst du den Slot
   (der passende Filamenttyp wird vorgeschlagen). Danach siehst du Fortschritt und Restzeit live.
   **Wenn irgendwas an der Cloud scheitert, fällt der KI-Slicer automatisch auf Weg 1 zurück.**
3. **Herunterladen** für den USB-Stick.

Der Token liegt nur lokal in `cloud_token.json`. Behandle die Datei wie ein Passwort.
Probleme mit der Cloud stehen in `jobs/cloud_debug.log`, Tokens sind dort ausgeblendet.

Der Cloud-Zugang ist **nicht offiziell**. Er nutzt dasselbe Protokoll wie die
Home-Assistant-Erweiterung [hass-anycubic_cloud_v3](https://github.com/ljschmitt/hass-anycubic_cloud_v3) (GPL-3.0).
Anycubic kann das jederzeit ändern. Weg 1 funktioniert dann trotzdem weiter.

## WICHTIG: Druckkopf vermessen (für den konischen Modus)

Beim konischen Drucken liegt schon gedrucktes Material **höher** als die Düse.
Damit der Kopf nirgends dagegenfährt, braucht das Programm die Form der Unterseite deines
Druckkopfs. In `config.json` steht sie bei `head_profile` als Liste von Punkten
`[Abstand von der Düsenmitte, Höhe über der Düsenspitze]` in mm:

```json
"kobra_s1": { "head_profile": [[1.5, 1.0], [8.0, 4.0], [22.0, 7.0]] }
```

So misst du nach (Drucker aus, Düse kalt):
- Zuerst den **Silikonstrumpf bzw. Heizblock**: Wie weit reicht er seitlich von der Düsenmitte, und wie hoch über der Düsenspitze ist seine Unterkante?
- Dann den **Lüfterkanal**, die Bauteilkühlung oder sonst ein Teil, das tief hängt: ebenfalls seitlichen Abstand und Höhe messen.
- Nimm den **ungünstigsten** Punkt in jede Richtung.

Daraus berechnet das Programm den größten sicheren Kegelwinkel. Mit den Standardwerten
sind das 17,7°. Diese Werte sind vorsichtig geschätzt und **nicht gemessen**.

## Sicherheitsprüfung

Jeder G-Code wird vor der Freigabe mit dem Original von OrcaSlicer verglichen. Geprüft werden:

- **Steuerbefehle:** Temperaturen, Lüfter, Start- und End-G-Code müssen unverändert sein.
- **Geschwindigkeiten:** Es dürfen keine neuen Geschwindigkeiten auftauchen. Genau daran wäre der Fehler aus 1.3.3 sofort aufgefallen.
- **Filamentmenge und Rückzüge**
- **Bett und Höhe:** keine Bewegung außerhalb des Betts, die Düse nie ins Bett, nie über die Maschinenhöhe.
- **Druckverlauf:** keine Höhensprünge beim Drucken, keine Überextrusion.
- **Druckzeit:** wird realistisch geschätzt, mit Bremse der Z-Achse. Kriecht der Drucker, schlägt die Prüfung an.
- **Kollision mit dem Druckkopf**

Fällt **eine** Prüfung durch, wird der G-Code gesperrt. Dann gibt es keinen Download, keine Cloud und keinen Druck.
Stattdessen bietet der KI-Slicer an, ohne nicht-planar neu zu slicen. Die Tests in `tests/test_validate.py`
bauen absichtlich kaputte G-Codes aus einem echten Orca-Druck und prüfen, dass jeder davon gesperrt wird.

## Ehrliche Hinweise

- **Erst klein testen.** Fang mit einem kleinen Teil an und bleib beim ersten nicht-planaren Druck daneben stehen, die Hand nah am Not-Aus.
- Getestet ist die Nachbearbeitung mit G-Code im OrcaSlicer-Format von einem eigenen Test-Slicer.
  Mit deinem echten OrcaSlicer läuft es hier zum ersten Mal. Wenn etwas schiefgeht, steht im
  Ordner `jobs/<id>/` die Datei `orca_log.txt` mit dem genauen Aufruf und der Ausgabe.
- Nachteile im **konischen Modus**:
  - Er ist langsamer, weil die Z-Achse bremst (Kobra 3 V2: 10 mm/s). Die Zeitschätzung von Orca stimmt deshalb nicht mehr.
  - Der Rand des Teils wird erst später aufs Bett gelegt. Saubere Haftung ist hier also besonders wichtig.
  - Oberseiten werden leicht kegelförmig.
  - Er klappt am besten bei ungefähr runden Teilen, zum Beispiel Trichter, Pilz oder Kragen.
- Nachteile bei **glatten Oberseiten**: Die Oberseiten-Linien werden um höchstens eine halbe Schichthöhe angepasst. Bei steilen Flanken bleiben die Stufen an den Wänden sichtbar.
- Arc-Fitting (G2/G3) wird automatisch ausgeschaltet, sonst klappt die Nachbearbeitung nicht.

## Aufbau

```
launcher.pyw           Start ohne Konsole, Update-Prüfung
app.py                 Webserver (FastAPI)
static/index.html      Oberfläche mit 3D-Vorschau (three.js)
kislicer/analysis.py   Geometrie-Analyse (Überhänge, gewölbte Oberseiten …)
kislicer/planner.py    Claude wählt die Einstellungen (Tool-Call), sonst Regeln
kislicer/slicer.py     OrcaSlicer-Aufruf, Profile, Ablauf
kislicer/gcode.py      nicht-planare Nachbearbeitung + Kollisionsprüfung
kislicer/output.py     Dateiname, Ablage, Explorer, Cloud-Seite, Vorschaubild
kislicer/cloud.py      Anycubic-Cloud-Client (Upload, Druckstart, Status)
kislicer/updater.py    Automatische Updates von GitHub
installer/             Windows-Installer (python tools/build_installer.py baut die .bat)
profiles/              flache Orca-Profile für Kobra S1 / Kobra 3 V2
tools/update_profiles.py  Profile aus einer neueren Orca-Version neu erzeugen
tests/                 Tests mit Mini-Slicer und nachgebauter Cloud (python tests/test_app.py, tests/test_cloud.py)
```

Profile aktualisieren:
`python tools/update_profiles.py <OrcaSlicer>/resources/profiles/Anycubic`

## Lizenz

Die Druckerprofile stammen aus OrcaSlicer (AGPL-3.0), das Cloud-Protokoll aus
hass-anycubic_cloud_v3 (GPL-3.0). Wenn du den KI-Slicer weitergibst oder verkaufst, gelten deshalb diese
Lizenzen: Der Quellcode muss mitgegeben werden.
