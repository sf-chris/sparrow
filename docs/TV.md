# Playing on a TV

One **Play on TV** button, on the player and on the title page, lists every way
Sparrow can reach a TV right now, best first, in plain names:

| Way | Where it works | How |
|---|---|---|
| **A TV connected by code** (`screens.py`, `TvScreen.tsx`) | Anywhere: a parent's house, a hotel. No Sparrow computer needed there. | The TV's own web browser opens Sparrow's TV page (`/tv`), shows a code and a QR code; the phone enters it once. The TV page plays the session's signed cast links from the home server and reports where it is. |
| **TVs a Sparrow computer sees** (`tv_devices.py`, `tvs.py`) | At home, on a network with a Sparrow Node. | The node finds Google Cast and DLNA TVs beside it, reports them when it checks in, and tells the chosen TV to play the cast links. |
| **AirPlay** (`Watch.tsx`) | iPhone, iPad, Mac: Safari, and Chrome and others on iOS. | The video element's own AirPlay picker. Offered on every Apple device, since Chrome on iOS may not tell the page AirPlay is there. |
| **Cast from this browser** (`Watch.tsx`) | Chrome on Android and desktop. | The Remote Playback API. |
| **Connect a TV** | Always last, and first when nothing else is reachable. | The steps and the short address, then the code. |

For the first two the phone becomes the remote (`/remote/:kind/:id`): play and
pause, back 10 s and forward 30 s, a seek bar, subtitles, Stop, **Watch on this
phone** (stops the TV, waits for its last report and resumes on the phone at
that place) and, at the end of an episode, **Play the next one on the TV**.

Sparrow picks the obvious choice: a ready TV in this house (the TV page and the
phone come from the same internet address), else the TV used last on this
phone, is offered first as **Play on Mum's TV**. A play sent to a paired TV whose
page isn't open waits up to 15 minutes; opening Sparrow on the TV starts it.

## The TV page and pairing

- `POST /api/v1/screen/start` `{token?, abilities}`: a new TV gets a long random
  key (kept in the TV browser's local storage, stored by Sparrow only as a
  digest) and a six-character code (no I, O, 0 or 1) that lasts 15 minutes and
  works once. `abilities` is what its browser plays well (`canPlayType` says
  "probably"), so the phone asks for the file as it is when the TV can play it
  and a converted copy when it can't.
- `GET /api/v1/screen/wait?after=` (`Authorization: Screen <key>`): a 25-second
  long poll that returns commands (`play`, `pause`, `resume`, `seek`, `stop`,
  `subtitle`, `people`) plus the current code and who is connected.
- `POST /api/v1/screen/state`: the TV's state and position every 5 s and on every
  change. A report saves the place only for the session that TV was told to
  play, only while the person who started it is still connected, and with the
  same ordering rule as the phone's own progress.
- Phone side (signed in): `GET /api/v1/tvs` (paired TVs, TVs computers see, and
  the addresses to open on a TV), `POST /api/v1/screens/pair` `{code, name}`,
  `GET|PATCH|DELETE /api/v1/screens/{id}`, `POST …/play` `{session_id, subtitle}`,
  `POST …/control` `{action, position?, index?}`. Settings → TVs lists, renames
  and forgets them.

Guardrails, all in the server: pairing needs a signed-in phone; ten wrong codes
per person per 15 minutes; thirty new TVs per address per hour; unpaired TVs are
forgotten after a day and a person's TV after 90 days unused; a TV only ever
receives commands meant for it. The TV page needs no sign-in, so the identity
boundary passes `/api/v1/screen/` through to these checks, as it does node and
cast routes.

A TV's browser may refuse to start sound without a button press. The page then
starts the picture silent and shows **Press OK for sound**; the phone says the
same until OK is pressed.

The TV page is lazy-loaded (8.5 kB) and uses hls.js only for a converted copy on
a browser without native HLS.

### Getting the TV to the page

The picker shows the shortest address that works. With Sparrow Connect on, that
is the front-door link (`streamsparrow.com/h/<id>`): it remembers the home in a
cookie and lands on the home's sign-in page, which sends a TV's browser straight
to `/tv` (and offers "On a TV? Show a code" to any other). After that, typing
`streamsparrow.com` on that TV is enough, and the TV page remembers it is
paired. Without Connect it is this server's own address plus `/tv`.

**Not built (Phase B), written up for later:** a short `streamsparrow.com/tv`
on the Connect service that shows its own code, kept in memory for a few
minutes. A phone entering a code its home server doesn't know would ask Connect
(with the home's token) to claim it; Connect would send that waiting TV page to
`https://<id>.h.streamsparrow.com/tv?claim=<one-time token>`, and the home would
trade the claim for a TV key already paired to that person. Connect would keep
nothing lasting: a code → home address entry that expires in minutes. It needs a
Connect release (deployed separately), so it waits.

## TVs a Sparrow computer sees

The node package is the server's code plus httpx, and a node updates only its
code, so this uses the standard library and httpx and installs nothing:

- **Google Cast**: a legacy-unicast multicast DNS query for `_googlecast._tcp`
  (answered straight back to the asking port; checked against a real responder
  on the office network), keeping devices with a screen and leaving out speakers
  and groups. Control is Cast's own protocol: TLS to port 8009 with the device's
  self-signed certificate, four-byte length-prefixed protobuf frames (the six
  fields are encoded by hand) carrying JSON, Google's Default Media Receiver
  (`CC1AD845`), `LOAD` from the resume point with an optional WebVTT text track,
  then `PLAY`/`PAUSE`/`SEEK`/`STOP`/`SET_VOLUME` and status.
- **DLNA renderers**: SSDP `M-SEARCH` for `MediaRenderer:1`, the device
  description (private addresses only, each address described once), a
  `GetProtocolInfo` check that leaves out speakers, then AVTransport
  (`SetAVTransportURI` with DIDL-Lite, `Play`, `Pause`, `Seek`, `Stop`, position
  and transport state) and RenderingControl for volume.
- **AirPlay** from a computer isn't attempted: AirPlay 2 receivers need a pairing
  a server can't do quietly, and the phone's own AirPlay already covers it.

A node looks every minute while it runs (`SPARROW_TVS=off` stops it) and reports
`capabilities.tvs` on every check-in; the picker also asks every computer to look
again (`POST /api/v1/tvs/look`). Operations `tv_discover`, `tv_play`,
`tv_control` and `tv_status` run on the computer that sees the TV and are
transient. A computer only drives a TV it found itself, and only hands it this
server's `/api/v1/cast/` links, made absolute with the address that computer
uses for the server, so a TV beside it can fetch them. If a Cast TV refuses a
plain `http://` link, the node tries the Sparrow Connect HTTPS address.

While a TV plays, the server asks it where it is every 10 seconds and saves the
place, so the phone can sleep (`tvs.py`). Changing subtitles on a Cast TV starts
it again from the same place with the new track. DLNA TVs get no subtitles.

The server's own built-in computer looks only with `SPARROW_TVS=on`, and only
finds anything with host networking: the container's bridge network can't see
multicast on the house network.

## Tested, and not yet

Tested here (no TVs on this network):

- `tests/test_tv.py`, 16 tests: pairing, a play waiting for the TV page, reports
  saving the place, controls in order, finishing marks watched, the guardrails
  (keys, other people, wrong-code and new-TV limits, forgetting), TVs a computer
  sees (listing, scoped by computer access, play, following, stop); Cast against
  a fake receiver over a socket pair (launch, load with subtitles from the resume
  point, heartbeat, pause, seek, volume, stop, refused loads, another app
  showing); DLNA against a fake renderer (play, seek to the resume point, pause,
  volume, stop, refusals); multicast DNS and SSDP discovery against fake
  responders; the executor's `tv_*` operations, the http → https fallback and
  the guardrail on links.
- `tests/browser/tv.cjs`: two real Chrome browsers against the fixture server,
  a TV page and a phone: the code, Connect a TV, the TV playing the file as it
  is, the remote showing it, pause from the phone, the picker offering the TV
  first, Watch on this phone resuming at the TV's place, a converted copy
  playing on the TV page through hls.js, and (with
  `SPARROW_TV_AUTOPLAY=strict`) the Press OK for sound path.

Not tested on real hardware: any smart-TV browser (Samsung Tizen, LG webOS;
Google TV and Android TV have no browser until one is installed), a real
Chromecast (whether the Default Media Receiver accepts `http://` media from a
LAN address, which is why the HTTPS fallback exists), real DLNA TVs (many play
MP4 H.264 but not HLS, so a converted copy may not play on them), and AirPlay
from Chrome on iOS through the Connect address.
