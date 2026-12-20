# StockLens Remote Access (Tailscale HTTPS)

The dashboard binds `127.0.0.1:8730` by default and must **never** be exposed
on a raw public interface. This document describes the supported way to reach
it securely from other devices (e.g. an Android phone) on your tailnet.

> **Status:** Tailscale is not currently installed on this host. Installing it
> requires root (`sudo`) — that step is an owner action. Everything after the
> install is per-user and can be done without root.

## 1. Install Tailscale (owner action, requires sudo)

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up          # opens a browser login URL; authenticate your tailnet
```

Note the machine's tailnet name/DNS name:

```bash
tailscale status           # e.g. "your-host.tailnet-1234.ts.net"
```

## 2. Serve the dashboard over HTTPS with `tailscale serve`

`tailscale serve` terminates TLS with a Tailnet-issued certificate and proxies
to the loopback dashboard. Run as your user (no sudo):

```bash
tailscale serve --bg --https=443 --set-path / http://127.0.0.1:8730
tailscale serve status     # verify: https://<machine>.<tailnet>.ts.net/ -> proxy 127.0.0.1:8730
```

Access from any device on the tailnet: `https://<machine>.<tailnet>.ts.net/`

## 3. Configure StockLens for the proxied setup

Two environment variables matter once a reverse proxy is in the path. Add them
as a systemd override so the service picks them up:

```bash
systemctl --user edit stocklens-dashboard.service
```

Add:

```ini
[Service]
Environment=STOCKLENS_DASHBOARD_COOKIE_SECURE=1
Environment=STOCKLENS_TRUSTED_PROXIES=127.0.0.1
```

Then:

```bash
systemctl --user daemon-reload && systemctl --user restart stocklens-dashboard.service
```

- `STOCKLENS_DASHBOARD_COOKIE_SECURE=1` — tailscale serve is HTTPS, so the
  session cookie gets the `Secure` flag (never sent over plain HTTP).
- `STOCKLENS_TRUSTED_PROXIES=127.0.0.1` — `tailscale serve` proxies from
  loopback, so `X-Forwarded-For` from that peer is trusted (login throttling
  then keys on the real tailnet client IP). XFF from any other peer is
  ignored — this is the default and must not be broadened carelessly.

## 4. Android

1. Install the **Tailscale** app from Play Store, log into the same tailnet.
2. Open `https://<machine>.<tailnet>.ts.net/` in the browser.
3. Log in with the dashboard password (set via
   `.venv/bin/python -m stocklens dashboard set-password`).

The layout is responsive and targets 390×844, Galaxy Note 412×915
(portrait) and 915×412 (landscape):

- `viewport-fit=cover` + `env(safe-area-inset-*)` padding: the header clears
  the camera cutout (top in portrait, side in landscape) and the tab bar
  clears the gesture bar.
- Dark mode is declared (`<meta name="color-scheme" content="dark">` and CSS
  `color-scheme: dark` on `:root`), so Chrome's auto-dark and Samsung
  Internet's dark mode leave the UI's own colours alone. Not yet checked on a
  real device in Samsung Internet; if it still recolours, check that the
  browser's "Dark mode for websites" is not forced on for this site.
- Touch screens: tap targets ≥ 44 px, inputs 16 px (no zoom on focus).
- Bottom bar: Market, Chart, Portfolio, Company and **More** (a sheet with
  the other sections; "More" is highlighted while one of them is open).
- Header chip = server status: green **Online** (the StockLens server
  answers), red **Offline** (it does not; figures on screen may be stale),
  grey **Sign in** (session expired). Tap/hover for the explanation.
- Landscape phones keep the mobile layout (the sidebar needs ≥ 900 px wide
  AND ≥ 501 px tall), so tables use the full width.

### Add to home screen (PWA)

`/manifest.json` (name StockLens, standalone, dark theme, 192/512 icons) and
a shell-only service worker `/sw.js` are served. The worker never handles
`/api/*` (no cached prices or portfolio data) and is network-first for the
app shell, so a restart's new code is never hidden behind a cache.

**Installing requires HTTPS** (browsers register service workers and offer
"Install app" only in a secure context). Over plain `http://<ip>:8730` the
site still works, just without install/offline. With `tailscale serve`
(section 2) open `https://<machine>.<tailnet>.ts.net/` in Chrome or Samsung
Internet → menu → **Add to home screen / Install app**. To regenerate the
icons: `.venv/bin/python scripts/make_icons.py`.

## 5. Zero-install alternative: SSH tunnel

If you'd rather not install Tailscale, forward the port over SSH from any
machine that can reach this host:

```bash
ssh -L 8730:127.0.0.1:8730 kennyhor@<host>
# then browse http://127.0.0.1:8730/  (leave STOCKLENS_DASHBOARD_COOKIE_SECURE unset)
```

## Security checklist

- [ ] Dashboard bound to `127.0.0.1` (default — do not change `DASHBOARD_HOST`).
- [ ] `STOCKLENS_DASHBOARD_COOKIE_SECURE=1` whenever served over HTTPS.
- [ ] `STOCKLENS_TRUSTED_PROXIES` lists only peers that actually terminate TLS
      for the dashboard (typically just `127.0.0.1` for tailscale serve).
- [ ] Dashboard password set and rotated periodically
      (`dashboard set-password`; stored as a PBKDF2 hash, 0600).
- [ ] CSP `frame-ancestors 'none'` intact (blocks clickframing; do not add
      `'unsafe-frame'` or widen `frame-ancestors`).
- [ ] No automated trade execution anywhere (read-only by design).