# Atlas spending guard

The monthly INR budget filtered to Atlas publishes current cost updates to
`atlas-budget`. Its authenticated push subscription `atlas-budget-stop`
invokes the internal `atlas-budget-guard` service in Mumbai. The handler checks
the source budget, account, schema, billing month and currency. A reported
cost of at least ₹70 triggers manual scaling to zero for `atlas-demo` only.
The guard has no project-wide update role. Its service-specific role allows
getting and updating the demo, plus actAs on its runtime identity.

Budget notifications are delayed and can skip over the threshold. Registry,
logging, Pub/Sub and guard costs may continue. This is not a hard cap.
Keep the budget restricted to the Atlas project. Recreating the budget changes
its ID and requires updating the guard environment.

Check Cloud Run logs for `budget_action`. A normal shutdown returns `pending`
and requests a Pub/Sub retry until a subsequent check sees `stopped`.
`validated` means the provider accepted a dry run only. Never send a synthetic
threshold event without the string attribute `dryRun=true`.

To restore after the billing month resets, first check the current Atlas
spend. Then run in PowerShell

```powershell
gcloud.cmd run services update atlas-demo --project=atlas-518205 --region=asia-south1 --scaling=auto --min=0 --max=1
```

A new over-threshold notification will stop a manually restored service again.
The guard does not disable billing, delete data or restart the app automatically.
