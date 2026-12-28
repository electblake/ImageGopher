# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.17.3] - 2026-12-28

### Fixed

- Removed links from the input list and results as soon as they entered **Downloads**, preventing repeat downloads on the next scan. Links that were not queued remain available.
- Kept new **Forums** batches separate when the query changed or a scan was running, so older results could not reappear under the wrong folder.

## [0.17.2] - 2026-12-28

### Fixed

- Prevented **Forums** searches and history loads from changing the download folder for existing **Links** results. **Send to Links** now copies the forum query only when starting a new collection.

## [0.17.1] - 2026-12-27

### Fixed

- Switched Reddit searches in **Forums** to Reddit’s classic search page in the selected Chrome profile. Searches now use the profile’s existing sign-in and prompt you in Chrome if Reddit requires login.

## [0.17.0] - 2026-12-27

### Added

- Added download summaries to **Activity** showing saved, skipped and failed images by search provider and completed and failed links by input domain.

### Changed

- Spaced ImageBam and ImgBox page requests across workers, including requests from nested galleries.

### Fixed

- Corrected ImageTwist photo selection so advertising scripts no longer supply download URLs.
- Isolated forum searches by provider. A failed provider no longer prevents the remaining searches from running, and results share one history entry.
- Kept independent image downloads running when a request failed. The failed image and original error remain visible in **Activity**.

## [0.16.0] - 2026-12-22

### Added

- Added separate **Search**, **Links**, **Forums** and **Videos** checkboxes for each supported provider. Existing site choices carried over to each supported job.
- Added a **Results** column that counts all matching items in the active grid, including those below the fold.

### Changed

- Made **Search** hide or restore a provider’s results immediately, even during a search. Kept the query and other filters intact.
- Limited automatic provider activation to **Links** so it leaves other job settings unchanged.

## [0.15.0] - 2026-12-19

### Fixed

- Kept links sent from **Forums** during a scan in the input box for the next scan. They no longer replace results or enter the current scan’s history or automatic downloads.
- Preserved the current search and selected thumbnails when **Links** automatically enabled a provider.
- Kept the original **Forums** query and all its results when editing another tab during a search.
- Prevented overlapping selections from downloading the same image twice. The **Download** count excludes images already running or queued.
- Kept the automatic download choice, destination, naming and thread settings from the time a scan was queued.

## [0.14.0] - 2026-12-19

### Changed

- Made **History** the only place to restore a saved entry and its results. Replaced the folder icon with a clock and a counterclockwise arrow.
- Removed the history dropdown and **Load** button from Search and moved the download controls beside the thumbnail controls.

### Fixed

- Restored panel sizes and positions when reopening ImageGopher.
- Kept panels grouped as tabs across restarts, including the active tab in each group.

## [0.13.0] - 2026-12-19

### Added

- Added a responsive **Grid** and an optional **Masonry** layout to Search. Switching layouts keeps the same results and selection.
- Added **Selection Mode** for toggling thumbnails with a click. With it off, click to replace the selection, Ctrl-click to toggle an item or Shift-click to select a range.

### Changed

- Standardized **Select All**, **Select None** and **Invert Selection** above the thumbnails, hosts and results in Search, Links and Forums.
- Highlighted selected thumbnails with a frame. A download arrow marks available images, and a checkmark marks completed downloads.

## [0.12.0] - 2026-12-19

### Added

- Added a jobs queue in **Activity**. Run a search or scan alongside a download and queue more work while they run.
- Added **Pause**, **Resume**, **Stop** and **Clear** to the jobs queue and each active task queue. **Clear** removes waiting items and lets active work finish.

### Changed

- Moved progress controls from the tabs and status bar into **Activity**. Paused queues stay visible until they finish or stop.
- Moved activity, counts, throughput, elapsed time and ETA inside progress bars, including those in **Check for updates**.

## [0.11.1] - 2026-12-19

### Changed

- Renamed **Go to Bottom** to **Follow** in **Activity**. Click it after scrolling up to resume following new log entries.

### Removed

- Removed the **Copy selection** button from **Activity**. Ctrl+C still copies selected text.

### Fixed

- Kept **Activity** at the latest entry when the panel shrank or a long line added a horizontal scrollbar.

## [0.11.0] - 2026-12-19

### Added

- Added a filter to the **Providers** panel for Search, Links, Forums, and Video. Filtering the list leaves enabled providers unchanged.

### Changed

- Moved **Automatically enable providers** to the **Providers** panel. The setting is off by default and persists across sessions.
- Removed provider prompts and notices from **Links**. Downloads silently skip links that require a missing or disabled provider.

### Fixed

- Fixed searches stopping when a thumbnail returned HTTP 404. ImageGopher skips that result and continues with the remaining results and providers.
- Fixed automatic provider detection missing links found only in saved scan or check results when loading history.

## [0.10.0] - 2026-12-17

### Added

- Added **Help → About** with the installed ImageGopher version and links to GitHub and Releases.
- Added a list of libraries and tools to **About** with versions, authors, licenses, and GitHub links. FFmpeg appears when available on the system path.

## [0.9.1] - 2026-12-17

### Fixed

- Fixed **Links** stopping an entire download batch when a provider was missing or disabled. Only links from those providers are skipped.
- Fixed automatic downloads pausing for supported hosts without provider settings. The notice now appears in **Activity**.
- Fixed **Automatically download after scan** ignoring results collected before a scan failed. Clicking **Stop** still cancels automatic downloads.

## [0.9.0] - 2026-12-17

### Added

- Added **Allow verification in Chrome** to browser providers that normally run in the background. Enable it to bring Chrome forward and complete a verification prompt during a search.

### Changed

- Applied server-requested `Retry-After` delays to subsequent browser requests and direct downloads on the affected host. Other hosts can continue downloading.

### Fixed

- Fixed Google Images and Yandex searches timing out while you complete verification in Chrome.
- Fixed DuckDuckGo Images searches missing results that arrived during verification.

## [0.8.0] - 2026-12-16

### Added

- Added DeviantArt to **Manage Providers** with image search, gallery downloads, and provider settings.
- Added request counts, server messages, and live cooldown countdowns to worker rows in **Activity**.
- Added a **Limit** setting to **Search** that defaults to 1,500 unique results across all sites. ImageGopher remembers the setting between sessions.
- Added **Go to Bottom** to **Activity** to resume following new log entries after scrolling up.
- Added Tumblr image searches to **Search**, multi-image photosets to **Forums**, and Tumblr blog and post detection to **Links**.
- Added PornGIFPic pin searches to **Search** and support for pin and board URLs in **Links**.
- Added host filters to **Forums** that work alongside title filters as results arrive.
- Added **Select All**, **Deselect All**, **Invert Selection**, and live selection counts for hosts and visible results in **Links** and **Forums**. Hidden results keep their selections.

### Changed

- Paused automatic downloads for unlisted gallery sites so you can review the links first. Direct media links still download automatically.
- Updated DeviantArt API requests to follow server cooldowns and increase the delay after repeated rate limits.
- Applied **Forums** title exclusions as you type, including partial word matches.
- Moved the **Image hosts** label above the checkboxes in **Links**. Host checkboxes now wrap to fit the window in both **Links** and **Forums**.

### Removed

- Removed Pinterest pin searches and the **Send pins to Links** button from **Search**. You can still find boards in **Forums** and download pins and boards in **Links**.

### Fixed

- Fixed **Links** downloads bypassing disabled providers and ignoring provider timeouts and download intervals.
- Fixed Pictoa forum searches getting stuck at the age prompt.
- Fixed Scrolller searches in **Forums** so they show **Bring Chrome to foreground** when human verification is required and resume automatically afterward.
- Fixed Startpage Images searches stalling at rate limits. Searches now pause for the cooldown Startpage specifies and resume automatically without duplicating results.

## [0.7.1] - 2026-12-14

### Changed

- Made desktop and Start menu shortcuts optional in Windows Setup. Both checkboxes start unchecked on every install.

## [0.7.0] - 2026-12-14

### Added

- Added Scrolller collections, Reddit posts, Bellazon threads, Listal picture galleries, and Bunkr albums to **Forums**. Selected results can be sent to **Links**.
- Added RedGIFs, EroMe, and Imgur to **Search** and **Links**, including direct MP4 downloads.
- Added RedGIFs niche searches and EroMe and Imgur album searches to **Forums**.
- Added a **Video** icon in both provider lists for sites with direct MP4 support or a matching yt-dlp extractor.
- Added yt-dlp support for videos that gallery-dl delegates to it, including Pinterest HLS streams.
- Added Baidu Images and Startpage Images to **Search**, with previews and full-resolution image downloads.
- Added a **Quote queries** setting for each provider. Quoting defaults to off for FamousBoard, Pictoa, RedGIFs, Scrolller, Listal, and Bunkr.
- Added Phun thread searches and Pictoa album searches to **Forums**.
- Added **Forums** to search all enabled providers with the shared query, filter results by title, and send selected threads, galleries, and boards to Links.
- Added a semicolon-separated list of words to hide matching thread titles in **Forums**. Clicking **Filter** saves the list for future sessions.
- Added Viper and FamousBoard thread searches and FamousBoard post link scanning.
- Added ImageFap support for Forums and Links, with a configurable search page size. ImageFap searches stop at the first page without a matching title.
- Added Pinterest pin searches in Search and board searches in Forums. Both follow regional redirects and let you send selected results to Links.
- Added support for expanding nested gallery lists from providers including Behance, Flickr, ImageFap, and Pinterest.
- Added **Automatically download after scan** to **Links**. When enabled, a successful scan downloads all supported links. ImageGopher remembers the setting between sessions.

### Changed

- Updated the **Activity** log with millisecond timestamps and job durations. Each gallery-dl item now shows its worker and item IDs, elapsed time, warning and error counts, and exit code.
- Updated **Forums** and **Links** results to show the host, a checked selection box, and an **Open** link for each result.
- Replaced **Add site…** with **Add All** and **Remove All** in Manage Image Providers. Both actions include providers hidden by the search filter.
- Standardized History across all workflows with **Query / URL**, **Results**, and **When** columns.
- Shared the Chrome verification prompt between Search and Forums. Chrome stays minimized until you bring it forward and minimizes again after FamousBoard verification.
- Applied provider timeouts and page spacing to thread scans, with a three-second default interval for FamousBoard.
- Updated **Scan for Links** to show the percentage of input URLs completed, the current URL number, pages scanned in the current thread, and counts of unique links checked and supported links found.
- Moved gallery list scanning into **Scan for Links** and transferred saved Galleries history to Links.
- Added worker numbers, saved and skipped file counts, and exit codes to gallery download logs.
- Switched **Links** downloads to a shared queue so available workers can pick up the next link while respecting the per-host limit.

### Removed

- Removed the separate Galleries tab.

### Fixed

- Kept supported links from completed pages available for download and in History when a scan stopped or a later page failed.
- Restored native `gallery-dl` retries for temporary network failures and its built-in fallback URLs for downloads.

## [0.6.0] - 2026-12-13

### Changed

- Kept the Query fields in Search and Links in sync while keeping web page URLs separate.
- Replaced workflow initials in the provider lists with icons for Search, Links, and Galleries.

## [0.5.0] - 2026-12-13

### Added

- Added gallery and link scanning, with controls to send gallery results to Links, check URLs, and filter images by domain.
- Added a searchable provider list that remembers selections and shows which workflows each provider supports.
- Added per-host download limits, filename cleanup options, and progress updates for individual gallery files.
- Added separate, searchable histories for each tab and shared recent query suggestions across tabs.
- Added a prompt to bring Chrome to the foreground when Google requires verification.

### Fixed

- Kept partial search results available for download when a later page timed out or a provider failed.

## [0.4.0] - 2026-12-13

### Added

- Added **Help → Check for updates...** to check GitHub, download a newer Windows installer, and launch it after ImageGopher exits.
- Added a **Last used** column to Image Providers and a control to reset each provider's date.
- Added a Windows desktop shortcut and the ImageGopher mascot to the app window, taskbar, shortcuts, and installer.

### Changed

- Made history entries fit on one row with Load and Delete icons and tooltips for truncated text.
- Made Monokai the default theme for users without a saved theme.

## [0.3.0] - 2026-12-13

### Added

- Added a Browser Profiles dock to create, select, open, rename, and delete Chrome sessions in a shared parent folder.
- Added a History dock with a history limit and controls to load or delete individual searches.
- Added `--no-profile` for temporary sessions with isolated settings, search history, and Chrome data.

### Changed

- Left history unselected by default and added a Load button to restore a saved query and its results.
- Minimized Chrome during automatic indexing and reused one tab across providers to avoid restoring the window.

### Fixed

- Fixed DuckDuckGo Images pagination by scrolling the live results page to load subsequent batches.

## [0.2.0] - 2026-12-13

### Added

- Added Bing Images and Yandex Images as search providers.
- Added automatic indexing for Flickr and DuckDuckGo Images.
- Added width and height filters for new and saved search results.
- Added a search history limit and a control to clear results.
- Added live activity logs and download progress counts.
- Added concurrent downloads with overall and per-host thread limits.
- Added a helper to check whether `gallery-dl` supports a URL without fetching it.
- Added the Release This skill to publish GitHub releases with the Windows installer attached.

### Changed

- Wrapped search queries in double quotes unless they already contained double quotes.
- Applied each provider's timeout and request spacing to downloads from mixed results.
