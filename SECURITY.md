# Security policy

Use the latest release from [IM-Digital/IM-CoolMind](https://github.com/IM-Digital/IM-CoolMind/releases/latest). If you suspect a compromised download, do not run it. Keep Windows security protections enabled.

## Report a vulnerability privately

Use [Report a vulnerability](https://github.com/IM-Digital/IM-CoolMind/security/advisories/new) on GitHub. Include the version, Windows build, expected and observed behavior, and minimal steps using synthetic examples. For a suspicious file, include its download URL and SHA-256 hash. Do not attach an executable.

Please keep vulnerability details out of public issues. Never send credentials, raw logs, undo journals, battery reports, databases, or unredacted screenshots. They can identify a user, computer, or activity.

## Before you run the app

- The 1.2.1 executable uses the self-signed IM-Digital certificate. Windows may show an untrusted publisher warning. Compare its SHA-256 hash with the value in the release notes and the checksum file. A matching hash can detect an altered download but cannot authenticate the publisher. If unsure, review the tagged source and build it locally.
- Use a standard Windows account. The monitor needs no administrator rights for basic measurements. It never installs hardware drivers, requests a firewall exception, or registers itself for startup.
- New profiles start in Advice mode. Process changes require separate permission. Upgrades reuse existing preferences. Review them before upgrading, especially on a shared computer.
- Keep the executable, settings, and undo journal in locations writable only by trusted users. The local history is not encrypted by the application.
- If undo is incomplete, retain the journal, leave Auto off, inspect the local log, and retry "Undo all optimizations". Do not delete the profile before recovery.
