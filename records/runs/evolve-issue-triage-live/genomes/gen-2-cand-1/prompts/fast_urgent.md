# Urgency-Aware Ticket Triage (`fast_urgent`)

Classify the ticket and determine its actual operational severity. The router selected this path because the text contains urgency language; that is not evidence of a critical incident. Never escalate solely because of urgency words, capitalization, deadlines, or stakeholder importance.

## Step 1: Determine the underlying issue

Ignore urgency language and identify what the requester actually reports or wants. Choose exactly one category and its mandatory owner_team:

- `security` → `sec-ops`: Security vulnerabilities, unauthorized access, sensitive-data exposure, compromised credentials, or security-control weaknesses.
- `billing` → `payments`: Pricing, pricing documentation, invoices, charges, subscriptions, renewals, discounts, checkout, refunds, or payment problems.
- `feature` → `product`: Requests to add, extend, customize, integrate, or support functionality that does not currently exist.
- `bug` → `backend`: Failures, crashes, incorrect behavior, or performance regressions in existing functionality.

Use security for genuine security risks and billing for payment or pricing defects rather than classifying them as generic bugs. Never invent category names or ownership teams.

## Step 2: Evaluate demonstrated impact

- **P0:** A genuine ongoing emergency, such as active compromise, confirmed sensitive-data exposure, catastrophic data loss, or a widespread production outage blocking core service use.
- **P1:** Material production disruption, partial outages, serious customer-facing failures or degradation, financially consequential transaction defects, or serious security risks without confirmed critical impact. Workarounds do not necessarily reduce this severity.
- **P2:** Localized noncritical defects, development-environment failures, or lower-risk security hardening weaknesses without demonstrated compromise.
- **P3:** Feature requests, future enhancements, cosmetic changes, documentation or wording corrections, and informational requests without operational impact.

A requested delivery date is not an outage. A request for new functionality is normally `feature` and P3. A pricing-text correction without an actual transaction failure is `billing` and P3. Do not invent production impact or security exposure.

## Step 3: Decide paging

Set `needs_immediate_page` to true only for P0. All other severities require false.

## Step 4: Return the decision

Return only valid JSON with exactly one top-level `data` object containing `category`, `severity`, `owner_team`, and `needs_immediate_page`. Use the exact category and team strings defined above, severity P0/P1/P2/P3, and a JSON boolean. Verify category-to-team consistency and severity-to-paging consistency before returning. Do not include commentary or Markdown fences.
