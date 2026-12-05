# Changelog

What changed in each Docent release. Older releases are described on the
[GitHub releases page](https://github.com/danmunz/docent/releases).

## 2.0.2

### Fixed

- **A retry of Show on the Frame always sends the work again when it needs
  to.** In 2.0.1, if the Frame didn't answer Docent's "what's showing?" check,
  the retry stopped there without resending, and the last retry could do the
  same. Now an unanswered check makes the next retry send the work, and a
  check the TV rejects no longer shows up as "The TV refused the request."
- The README now covers a slow or silent Show under Troubleshooting.

## 2.0.1

### Fixed

- **Show on the Frame no longer times out when the TV has already switched.**
  A Frame can put the work up and never answer the request, as a 2022 Frame
  did a minute after a batch of uploads. Docent now asks the TV what it is
  showing before trying again, and counts it done if the work is up. The page
  waits as long as Docent keeps trying, instead of giving up at 30 seconds
  and letting a second click queue behind the first. A TV that never answers
  gets a plain "It may have switched anyway — look at the TV" note rather than
  an error, and a TV Docent can't reach says so.

## 2.0.0

Docent 2 is a new design and a set of things people asked for. Your data
comes along as it is: there is no migration step, and you can go back to
1.5.2 if you need to.

### A new design

- **Silkscreen.** A paper ground, ink keylines and colour fields drawn from
  the artwork itself, with Archivo headlines and Newsreader wall labels.
- **The home screen** shows what is on the Frame now, with three "Try next"
  suggestions beside it.
- **The collection** is a mosaic of your works with titles on every tile,
  grouping by year, artist, movement or medium, and three tile sizes.
- **The details drawer** gives each work a wall label, its matte, and links
  out to Wikipedia. **Full screen** shows the work bare or in its matte.
- **Adding art** goes in three steps (review, crop, send), with a crop editor
  that suggests a 16:9 crop and warns when a picture is too small to look
  sharp on a 4K screen.
- Dialogs, confirmations and messages say what will happen in plain words,
  and anything that removes work from the Frame asks first.

### New

- **Favorites.** Heart a work and filter by it. Favorites are kept with
  Docent's own details, not on the TV.
- **Edit a work's details by hand** (title, artist, year, medium, note).
  Your edits stay through any later re-analysis, and sorting and grouping
  follow them; empty a field to go back to Docent's version (#60).
- **Look up a selection again.** Select works and choose "Look up again" to
  re-run the analysis on just those, with a time and cost estimate first
  (#88).
- **New work goes up without a matte** unless you choose one, and Docent
  remembers your choice for next time (#91).
- **Rename and delete collections** from the collection menu. Deleting a
  collection keeps the works in it; a Drive sync that filed into it now files
  into All artwork.
- **Keyboard:** arrow keys move between tiles (#30), and a "Skip to your
  collection" link leads past the header (#29).
- **Add to Home Screen:** Docent has a web app manifest and theme colour, so
  a phone or tablet can keep it as an app (#33).
- Docent keeps working when the browser refuses local storage, as private
  browsing can (#32).
- Large placements use cached 1280px previews, so the drawer and full screen
  view load quickly.

### Fixed

- **Thumbnails on 2022 Frames** (art API 4.x). These TVs ignore a thumbnail
  request that lacks a `request_id`, so thumbnails timed out. Docent now adds
  one for Frames on art API 4 or older. Thanks to
  [@Filip-Pajalic](https://github.com/Filip-Pajalic) for tracking this down
  (#95).
- The "Add to collection" menu stays above the group navigation bar, and the
  selection bar stays above it too. Thanks to
  [@elwynor](https://github.com/elwynor) (#98).
- The TV's matte and filter lists are fetched once and kept, instead of on
  every use (#34).
- Matte, filter and slideshow settings are checked before they reach the TV
  (#22).
- The selection bar fits on a phone, and a portrait tablet shows two columns
  of art at the default size instead of one.
- `/health`, the API description and the package all report the same
  version.
- Google Vision no longer puts a work's title in the artist field when its
  best guess is a generic word like "artwork", and a vague guess such as
  "style" no longer becomes the title. Thanks to
  [@Nitrowolf](https://github.com/Nitrowolf) for spotting it (#103).
- Sending art after the TV has been idle no longer fails: each upload starts
  on a fresh connection, since older Frames drop an idle one within seconds.
  When an upload does fail, the message says whether the TV refused the
  picture or couldn't be reached.
- After an upgrade the browser loads the new page instead of a cached old
  one.
- Atmosphere cards name the artist once, under the title, instead of twice.
- Group names from the analysis (medium, movement, mood) are escaped in the
  jump bar and section headers.
- **Large libraries on a first start.** With hundreds of works and no
  thumbnails cached yet, Docent fetched them all in the TV's order and the
  page gave up after half a minute, so the tiles on screen could say "Tap to
  retry" for many minutes. Now the thumbnails you're looking at are fetched
  next, and the page waits for the rest as long as the TV is still sending
  them (#67).
- Tapping a work whose thumbnail didn't arrive opens it, as well as trying
  the picture again.
- A title you gave a work in 1.5 is kept, instead of the analysis title
  taking its place.
- In Safari: Enter in the title box saves, Escape closes Atmosphere from its
  city field, and the crop editor's buttons stay in view on short screens and
  phones.
- "+ New collection" in the selection bar's menu puts the selected works in
  the new collection.
- Thumbnails come the quick way when Docent starts along with its computer.
  On a machine that had booted less than a minute earlier, such as a home
  server starting Docent at boot, Docent skipped the TV's batch thumbnail
  request as though it had just failed, and fetched them one at a time.
- On Python 3.10 and 3.11, a background thumbnail fetch could miss being
  stopped and wait five minutes before giving up, which could hold up
  quitting Docent.
- Docent no longer writes your Google Drive API key into its log. The key
  appeared there in full whenever a Drive sync ran. If you use Drive sync and
  have kept or shared old logs, consider making a new key.

### Under the hood

- One helper masks API keys wherever they are shown (#26).
- Runtime files (backups, caches, history) stay out of git and out of the
  Docker image.
- 241 tests, including ones that load a v1.5 data folder and check that v2
  reads it unchanged and only ever adds to it.

### Upgrading from 1.5

- **Your data:** v2 reads every v1 file as it is. It adds two optional
  fields to a work's entry (`favorite` and `user_meta`) and changes nothing
  else. Back up your data folder first if you like; nothing needs converting.
- **Going back to 1.5.2** works: v1 ignores the new fields and keeps them when
  it saves. One catch: if you rename a work in v1 after going back, and then
  return to v2, the name you gave it in v2 wins.
- **Docker:** `ghcr.io/danmunz/docent:latest` now points at 2.0.0, and
  auto-updaters such as Watchtower or Unraid's will move you to it. To roll
  back, pin `ghcr.io/danmunz/docent:1.5.2` and recreate the container; the
  same data volume works with both.
- **A collection called "Favorites":** if you made one in v1, it stays a
  collection, next to v2's heart Favorites. Rename or delete it from the
  collection menu if two is one too many.
