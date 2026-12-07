# About page (7 Dec 2026)

These checks ran on a test instance (port 8766, extraction disabled, all background services off) against a database
copy. The footer and job panel are hidden in the screenshots. Steps are in `steps.json` and `steps-responsive.json`;
the output is in `browser-log.jsonl`.

| Check | Result |
|---|---|
| Sidebar link (expanded) | Opens `#/about`. The About item is the only one marked `aria-current="page"`. Tab title: *About · Equity Research Desk* |
| Direct route | Reloading `#/about` opens the page with About active |
| Collapsed rail | The label collapses to zero width but stays the link's accessible name. Hover and keyboard focus both show the *About* tooltip |
| Contact links | `mailto:SherifKaroub83@gmail.com`, `https://wa.me/966565318694`, `https://wa.me/201095253921`, `https://www.linkedin.com/in/sherif-karoub/`. The external ones open in a new tab with `rel="noopener noreferrer"`. Each has a descriptive `aria-label` |
| Keyboard | Tab moves through the four contact links, then *About this installation*. Each shows a visible teal focus ring |
| Contrast (WCAG AA 4.5:1) | Lede on navy 11.1, kicker 8.2, market chips 13.1, body text 8.3, contact values 13.7. The lowest are the role line, contact labels and note, at 4.94 each |
| Widths | No horizontal scroll at 1440, 1024, 768 or 390 px. Below 1180 px the layout is one column, with the contact links side by side where they fit |
| Phone drawer (390 px) | The drawer shows the About label; choosing About or Comparison navigates and closes the drawer |
| Other navigation | Egypt market, CIB company page and My Simulations open as before. The *About this installation* drawer still works. No script errors |
