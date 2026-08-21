# 🏀 Basket Random

Ein selbstgebauter Nachbau des beliebten Physik-Basketballspiels **Basket Random**
(Vorbild: [crazygames.com/game/basket-random](https://www.crazygames.com/de/game/basket-random)).

Komplett in **einer einzigen HTML-Datei** – kein Build, keine Abhängigkeiten.
Einfach `index.html` im Browser öffnen und loslegen.

## 🎮 So wird gespielt

- Jeder Spieler steuert seine Ragdoll-Figur mit **nur einer Taste** (springen).
- Beim Springen schwingt das Bein hoch und schießt den Ball weg.
- Triff den Ball in den **gegnerischen Korb**, um zu punkten.
- **Jede Runde ist zufällig**: Korbhöhe, Spielerpositionen, Beinlänge und Ballgröße
  ändern sich – genau wie im Original.
- Wer zuerst **5 Punkte** hat, gewinnt.

## ⌨️ Steuerung

| Spieler | Taste |
|--------|-------|
| 🔵 Blau (links) | `W` |
| 🔴 Rot (rechts) | `↑` (Pfeil hoch) |

- **1-Spieler-Modus:** Du spielst Blau gegen eine CPU.
- **2-Spieler-Modus:** Zwei Menschen an einer Tastatur.
- **Touch:** Auf dem Handy einfach die linke bzw. rechte Bildschirmhälfte antippen.

## 🛠️ Technik

- Reines HTML5 `<canvas>` mit selbst geschriebener 2D-Physik
  (Schwerkraft, Kreis-Kollisionen, Impulsübertragung von den bewegten Gliedmaßen).
- Feste Substep-Simulation für stabile Kollisionen.
- Kein externer Code, keine Netzwerkanfragen – alles offline lauffähig.

## ▶️ Starten

```
# einfach die Datei öffnen
open index.html      # macOS
xdg-open index.html  # Linux
```

Viel Spaß! 🏀
