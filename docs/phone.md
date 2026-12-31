# Phone app

starfire can be added to the Home Screen of an iPhone or an Android phone. It then has its own icon and opens
full screen, without the browser's bars.

- Why `https`: over plain `http` a phone does not run a site as an app, and refuses it the microphone and passkeys.
- How to get it: put starfire behind a tunnel (Cloudflare Tunnel, for example) or a reverse proxy with a certificate.

## iPhone (Safari)

1. Open your starfire address in Safari and log in.
2. Tap **Share** (the square with an arrow). On newer iPhones it is under **···**.
3. Tap **Add to Home Screen**. If there is an **Open as Web App** switch, leave it on. Tap **Add**.
4. Open starfire from the new icon and log in once more: an app on the Home Screen does not share its login
   with Safari.

## Android (Chrome)

1. Open your starfire address in Chrome and log in.
2. Tap **Add to Home Screen** in the hint, or open Chrome's menu (**⋮**) and tap **Add to Home screen**.
3. Confirm Chrome's question, then open starfire from the new icon.

The hint shows once in a phone browser. The steps stay under **Settings > General > Add to Home Screen**. Neither
shows on a computer or in the installed app.

## Logging in

A login lasts 30 days and survives closing the app and restarting the phone. Passkeys work as in the browser.

If an access page stands in front of starfire (Cloudflare Access, for example) and its own login has ended,
starfire shows **Open the sign-in**. The button loads the page again, so the access page can ask you to sign in.

## What works, and what a phone does not allow

- **Links to other sites** open outside the app. A picture opens inside it, with a **Close** button.
- **Uploads**: **+**, **Upload files** opens the phone's own picker, with the camera where the phone offers it.
- **Downloads** on Android go to the phone's downloads. On an iPhone they open the share sheet: pick **Save to
  Files**. The iPhone holds the whole file in memory first, so download a large backup on a computer.
- **Voice input and voice calls** use the phone's speech recognition. An iPhone may refuse it to apps on the Home
  Screen. starfire then says so; use the microphone on the keyboard, or open starfire in Safari.
- **Spoken answers**: an iPhone only plays sound after a tap. Sending a message or starting a call counts as one.
- **Colours**: the app follows the theme you choose in starfire. The short opening screen is always dark, as a
  manifest has only one colour.

## What the phone keeps

On phones a small service worker keeps starfire's own scripts, styles and logo for the current version, and one
page that says starfire cannot be reached. That page opens without a connection, and also when starfire has not begun
to answer after about 8 seconds. It never keeps chats, pictures, files or any answer of the API. Logging out removes
the kept files, except those the login page and the offline page need. A new version is used the next time the app is
opened, and the old files are removed.

`SERVICE_WORKER=false` (and a restart) switches it off: each phone removes the worker and its files the next time it
opens starfire. See [Configuration](configuration.md).
