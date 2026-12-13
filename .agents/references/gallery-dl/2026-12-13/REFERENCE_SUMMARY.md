# gallery-dl command guide

Reference date **2026-12-13** · Repository tag **v1.32.22**

## Start with the executable

```powershell
gallery-dl --version
gallery-dl --help
gallery-dl --list-modules
gallery-dl --list-extractors flickr
```

The [upstream usage guide](raw.githubusercontent.com/mikf/gallery-dl/v1.32.22/upstream-readme.md) gives the basic form `gallery-dl [OPTIONS]... URLS...`. An extractor recognizes a URL and enumerates the items it contains. One provider can have separate extractors for albums, profiles and individual images. Use `--list-modules` for provider identifiers and `--list-extractors` for example URLs. Omit the category to see all extractors.

**Local observation.** On this machine `gallery-dl --version` returned `1.32.22`. The module list included Flickr, Imgur, DeviantArt and Pixiv. The Flickr listing showed distinct album and favorites extractors. A default user configuration was present.

## Check a provider and URL

Use the [versioned provider table](raw.githubusercontent.com/mikf/gallery-dl/v1.32.22/docs/supportedsites.md) to check the site's supported URL types and authentication column. For example, Flickr lists albums and galleries with OAuth support, while Imgur lists albums and individual images. The [official online directory](https://gdl-org.github.io/docs/supportedsites.html) can change independently of the installed command. Its [local text capture](gdl-org.github.io/docs/supportedsites.md) loses table formatting.

In PowerShell, set `$url` to a supported URL. These commands contact the provider without downloading media. Run each separately.

```powershell
gallery-dl --simulate "$url"
gallery-dl -K "$url"
gallery-dl -j "$url"
```

Use `--simulate` to exercise extraction, `-K` to see fields available for filename templates and `-j` for JSON output. Use `-J` to resolve intermediate URLs too.

## Select a configuration per download

For an ImageGopher job, pass the executable and each argument separately. Choose a JSON file for the job and use `--config-ignore` to exclude default files, including any credentials they supply. Without that flag, `-c FILE` adds to the usual configuration. Later files merge into earlier ones and override matching settings.

For example, save this as `photos.json` in the working directory. A second profile can set a different base directory.

```json
{"extractor": {"base-directory": "./downloads/photos"}}
```

```powershell
gallery-dl --config-ignore --config-json .\photos.json "$url"
gallery-dl --config-ignore -c .\base.json -c .\album.json "$url"
```

The second example assumes both files exist. Use `--config-status` to see default file locations and `-o KEY=VALUE` for a single command-line setting.

## Choose the contents of a download

These independent examples use explicit options. Replace `$url` with the job URL or supply `urls.txt` with one URL per line.

```powershell
# First five files in one exact folder
gallery-dl --config-ignore -D .\sample --range 1-5 "$url"

# Media with per-file JSON and gallery-level info.json
gallery-dl --config-ignore -d .\library --write-metadata --write-info-json "$url"

# Package a gallery as ZIP, or use --cbz for a comic archive
gallery-dl --config-ignore -d .\bundles --zip "$url"

# Repeat a batch while skipping previously recorded successes
gallery-dl --config-ignore -i .\urls.txt -d .\library --download-archive .\history.sqlite3
```

Lowercase `-d` sets the root and keeps extractor subdirectories. Uppercase `-D` selects the exact folder. The download archive tracks completed items across runs. Only reuse it across jobs that should share skip history.

See the [tagged command options](raw.githubusercontent.com/mikf/gallery-dl/v1.32.22/docs/options.md) for details. After upgrading, check the executable's help and provider list again.
