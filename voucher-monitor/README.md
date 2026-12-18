# Linux Foundation voucher monitor

Personal, serverless monitoring for **Linux Foundation certification and training bundles at 50% off or more**. No Telegram, paid API, server, or Python packages required. Receive ntfy push notifications, optional Gmail email copies, or both.

The default is deliberately broad: CKA + CKS, CKA + CKAD, the three-exam bundle, Kubestronaut/Golden Kubestronaut, certification pathways, Power Bundles and other qualifying bundles. It does not require CKA or CKS and ignores individual exam-only promotions. A sitewide voucher is eligible when the published offer also includes bundles.

## 1. Set up ntfy on your phone

1. Install **ntfy** from the [iOS App Store / Android links on ntfy.sh](https://ntfy.sh/).
2. Tap **Subscribe to topic** or the plus button. Use the default server `https://ntfy.sh`.
3. Choose a unique topic, ideally generated locally using:

   ```bash
   python3 -c "import secrets; print('lf-vouchers-'+secrets.token_hex(20))"
   ```

4. Enter that topic in the app (not the whole URL, if the app asks for a topic name).
5. Allow mobile notifications for the app, including background notifications.
6. Your topic URL is `https://ntfy.sh/<YOUR-GENERATED-TOPIC>`. Do not publish or share it. Basic public topics are effectively public to anyone who knows the name; a random name helps but is not access control. Never send confidential data. A private/reserved topic with access control is safer; depending on the ntfy plan, it may require a paid account. For such a topic, create a publishing access token and configure `NTFY_TOKEN` below, and sign in to subscribe on your phone.

Official docs: https://docs.ntfy.sh/subscribe/ and https://docs.ntfy.sh/publish/

## 2. Create a GitHub repository

1. Extract this ZIP; open the extracted repository directory. Hidden directory `.github` must be included.
2. Visit https://github.com/new.
3. Name it e.g. `lf-voucher-monitor`. **Private recommended**. Do not initialize a README, LICENSE, or .gitignore (they already exist where needed).
4. Create repository.
5. In Terminal, change into the extracted folder containing `monitor.py`:

   ```bash
   cd voucher-monitor
   git init -b main
   git add .
   git commit -m "Initial certification voucher monitor"
   git remote add origin https://github.com/YOUR_USERNAME/lf-voucher-monitor.git
   git push -u origin main
   ```

   Replace YOUR_USERNAME with your GitHub username. Authenticate using GitHub's normal Git authentication (GitHub CLI, credential manager or an authorized token). Never put tokens in source files. Alternatively, upload the files with GitHub's web UI, carefully preserving the hidden `.github/workflows/monitor.yml` path.

6. Navigate to **Settings → Actions → General**. Ensure Actions is enabled and the repository permits workflows to write contents. The workflow requests `contents: write` so that it can save notification history by committing only `state/alerts.json`. Organization policies and protected default branches may prevent writing; use a personal repository whose default branch permits this bot commit. If the workflow does not appear, verify the YAML file is on the default branch.

## 3. Add GitHub Actions secrets

In your repository, open **Settings → Secrets and variables → Actions → New repository secret**.

| Secret | Value | Required? |
|---|---|---|
| NTFY_URL | Full HTTPS topic URL, e.g. https://ntfy.sh/YOUR_RANDOM_TOPIC | Yes for ntfy |
| NTFY_TOKEN | Publishing access token for a private topic | Only if your topic requires authentication |
| GMAIL_USER | Full sender Gmail email address | Optional (all three Gmail secrets together) |
| GMAIL_APP_PASSWORD | Google-generated app password, never normal Gmail password | Optional |
| EMAIL_TO | Recipient email address (can be the same Gmail account) | Optional |

You need at least ntfy or the three Gmail secrets. When both are configured, each new offer is sent to both channels; Gmail is a backup copy and is attempted even if ntfy fails. No secrets go in config.json, the README or your local Git repository.

### Optional Gmail setup

1. Open https://myaccount.google.com/security, enable 2-Step Verification.
2. Open https://myaccount.google.com/apppasswords and generate an app password named something like Voucher Monitor.
3. Add it as GMAIL_APP_PASSWORD in GitHub Secrets; add GMAIL_USER and EMAIL_TO as above.
4. Google may not offer app passwords for some managed accounts, Advanced Protection users, and certain security configurations. If unavailable, use ntfy alone.
5. The script connects over TLS to smtp.gmail.com:465. Gmail may apply its usual sending restrictions.

Official instructions: https://support.google.com/accounts/answer/185833

## 4. Test before enabling real alerts

1. In GitHub, choose **Actions → Monitor certification vouchers**.
2. Select **Run workflow**, default branch, and mode **test**. Run it.
3. Check your phone and (if configured) Gmail. The test explicitly says it is not a real offer. It does not populate the deduplication history.
4. Run again with **dry-run**. This fetches the real sources, reports qualifying campaigns in the Actions log, sends no notification and makes no changes to alert history. No secrets are required for dry-run.
5. Run with **scan** when ready. This sends only fresh qualifying offers and commits the alert history. If nothing matches, no push or email is sent.
6. Check the run summary and step logs, not only the green checkmark. Partial source failures are logged; a total source failure or failed delivery fails the job.

You can also run tests locally using Python 3.11+:

```bash
python3 -m unittest discover -s tests -v
python3 monitor.py --mode dry-run
```

## 5. Hourly operation

Workflow cron is `17 * * * *` (minute 17 of each hour, UTC). In Malaysia it normally runs at 00:17, 01:17, 02:17, …, 23:17 MYT. Offset from the top of the hour helps reduce scheduling congestion. GitHub schedules are best effort, may be delayed or dropped, and only run on the default branch. No machine needs to be running.

GitHub Free private repositories have a monthly Actions usage allowance; hourly jobs can consume approximately 720–744 runs per month, each potentially more than one billed minute. Actual billed usage depends on execution duration and your plan. Check Settings → Billing and usage; if needed use `17 */2 * * *` for every two hours. Public repositories may have scheduled workflows disabled after 60 days without repository activity. See [GitHub documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

## 6. Customize what counts as a deal

Edit `config.json` on the default branch. Defaults:

```json
{
  "minimum_discount": 50,
  "scope": "all_bundles",
  "include_terms": []
}
```

The snippet shows just the three filter settings; retain the other source settings in the file.

- **all_bundles**: any recognized certification/training bundle, not just Kubernetes.
- **cka_cks**: named offers that explicitly mention both CKA and CKS, including the triple bundle or power bundle. Generic category offers do not pass this narrower filter even if they may include both exams.
- **include_terms**: case-insensitive required substrings of the offer name; all must match. Example `["Kubestronaut"]`. Empty means no extra restriction.
- **minimum_discount**: 50 includes exactly 50%; set 60 to only receive 60%+.
- **official_campaigns**: add any newly announced LF campaign landing page if automatic discovery misses it. Old campaign URLs may be removed.
- **max_discovered_pages**: limits the number of campaign links followed each scan; default 18. Adjust for speed or coverage.

Example real-world style alert (illustration only, not an active coupon):

```text
Linux Foundation bundle: 60% off
Cert Only Bundles (7)
Discount: 60%
Voucher: EXAMPLE60
Ends: 2027-07-20 07:59 MYT
Source: https://training.linuxfoundation.org/...
Published offer; confirm eligibility and final price at checkout.
```

The app notification opens the evidence page when tapped. The official bundle catalog page for CKA + CKS is https://training.linuxfoundation.org/certification/cka-cks-exam-bundle/. If the published price is USD 825, a 50% voucher gives USD 412.50 before tax/fees; actual prices vary. The script does not use an assumed base price or claim a final checkout price.

## 7. Sources and validation

Source list reviewed December 16, 2026:

| Source | Role |
|---|---|
| https://training.linuxfoundation.org/ | Official home page; discover campaign links |
| https://training.linuxfoundation.org/blog/ | Official announcements, discover new sale pages and official marketing redirects |
| https://training.linuxfoundation.org/december-2026-promo/ | Example current official campaign (40%, below threshold) |
| https://training.linuxfoundation.org/post-cyber-week-2026/ | Example expired historical campaign (60% bundles) |
| https://training.linuxfoundation.org/cyber-week-2026-cncf/ | Example historical CNCF promotion |
| https://github.com/techiescamp/linux-foundation-coupon | Community coupon tracker with dated campaign sections |
| https://github.com/techiescamp/black-friday-deals | Community sale tracker |
| https://kube.promo/ | Community voucher index |
| https://kube.promo/provider/linux-foundation-coupons/ | Community details |

Official sources take priority when the identical code and percentage are found from multiple sources. Community codes can be affiliate/referral codes. These pages are evidence, not checkout APIs.

The extractor looks for bundle language, an explicit percentage, an unambiguous coupon code, and a published expiration date with an explicit year. It rejects "up to" percentages, expired sections, unclear or missing dates, and future known start dates. It prefers published official purchase restrictions over unrelated gift voucher dates. When no specific time is supplied, date-only deadlines are interpreted as end of day UTC; confirm the timezone in the offer terms. MYT display is UTC+8.

The monitor is deliberately conservative: a site may list a valid code without an explicit expiry, show a code only in JavaScript, use a date format not recognized by the parser, or change its HTML. Such offers may be missed. No checkout simulation, purchases, or automated account access occur. Promotions may be limited to certain products, regions or individuals and can be withdrawn early; always confirm at the official checkout before paying. Consider subscribing to [the Linux Foundation newsletter](https://training.linuxfoundation.org/resources/newsletter/) as another free backup.

## 8. Deduplication and failure recovery

`state/alerts.json` persists across GitHub-hosted runners using ordinary Git commits, not ephemeral caches. The fingerprint is the normalized voucher code plus exact percentage. Several bundle categories sharing a code and discount are grouped into one alert. A better discount on the same code creates a new fingerprint. Reusing exactly the same code and percentage in a later sale is suppressed unless you remove its entry; this prevents floods from extensions or stale trackers.

Delivery is tracked per channel. A successfully delivered ntfy message stays recorded even if Gmail fails, and a failed channel can retry the next scan while the offer remains valid. Workflows run serially. If a run is canceled or the state commit/push fails after sending, an alert may repeat; exactly-once delivery is not guaranteed. Never manually clear the entire history unless you intentionally want to re-alert on still-active deals.

If state fails to push, inspect the Actions log for branch protection, concurrent edits, or permission errors. Fix those and run again. If you frequently edit config during scans, wait for the current run to finish first.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| No workflow | Confirm .github/workflows/monitor.yml is on the default branch and Actions is enabled. |
| Test message not received | Confirm topic URL, mobile notification permissions, private token permissions and app subscription. Check the failed step. |
| Gmail authentication failure | Use a Google app password (not account password); set all three Gmail secrets. |
| Dry run finds zero matches | This is normal when no qualifying live bundle is published. Look for source errors in scan logs. |
| Known deal not detected | Confirm explicit percent, code and current dates; add its official landing page to config; adapt parser and add a fixture if layout changed. |
| Duplicate alerts | Check state/alerts.json in main for committed delivery entries; ensure workflow default-branch writes succeed. |
| Scheduled job not seen | Check scheduled workflows are enabled and GitHub's Actions service status; run manually if necessary. |
| Source temporarily unavailable | Check logs; future hourly runs retry. Do not assume a failed page has no offers. |

## Project structure

```text
voucher-monitor/
  .github/workflows/monitor.yml    hourly workflow and manual modes
  .gitignore                       excludes environment files
  config.json                      source URLs and filters
  monitor.py                       discovery, validation, delivery, state
  state/alerts.json                persistent deduplication
  tests/test_monitor.py            offline regression tests
  README.md                        this guide
```

No pip install required. No credentials provided or needed to inspect this repository. Deployment and live notification delivery are performed in your own GitHub account.
