# SA deployment and recovery

## Prepare a private staging installation

1. Use a dedicated Windows service identity and a private release directory outside synchronized desktop folders. Restrict read access to the release, configuration, logs and backup keys. Grant write access only where needed for uploads, logs, temporary OCR files and certificate storage.
2. Install the approved Python 3.13 runtime, MySQL 8, a private Redis-compatible service and Caddy. From the project root, create a release-specific virtual environment and install the production dependencies. Verify Windows OCR support with a synthetic scanned PDF under the intended service identity. Preserve Smart App Control.

   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-production.txt
   .\.venv\Scripts\python.exe -m pip check
   ```

3. Supply a strong random persistent `SA_SECRET_KEY`, explicit `SA_ALLOWED_HOSTS`, `SA_DEBUG=false`, and the dedicated `SA_DB_HOST`, `SA_DB_PORT`, `SA_DB_NAME`, `SA_DB_USER` and `SA_DB_PASSWORD` through protected service configuration. The runtime account needs application DML only. Keep migration and trigger administration credentials separate. Use a private authenticated `SA_REDIS_URL`, with TLS for remote connections. Set `SA_PRIVATE_MEDIA_ROOT` to a persistent absolute private directory outside public static storage. Avoid logging connection strings, form bodies, PDF contents or cookies.
4. In staging, set the Django settings below. Verify the migration list against the approved release. Any pending migration requires separate review and authorization before a live change.

   ```powershell
   $env:DJANGO_SETTINGS_MODULE = 'config.production'
   .\.venv\Scripts\python.exe manage.py check --deploy
   .\.venv\Scripts\python.exe manage.py showmigrations --plan
   .\.venv\Scripts\python.exe manage.py collectstatic --noinput
   ```

5. Run `deploy/start.ps1` under the application identity. It starts Waitress on loopback port 8080 and trusts forwarding headers only from the local proxy. For the separate Caddy process, set `SA_PUBLIC_HOST` to the approved hostname and `SA_STATIC_ROOT` to the absolute collected `staticfiles` directory. Validate the configuration with `caddy validate --config deploy/Caddyfile --adapter caddyfile`. Start Caddy with that configuration only in the authorized environment. Keep upload storage outside its file server. Restrict firewall access to MySQL, Redis and the application listener. Configure service restart, certificate renewal, restricted logs and disk-space alerts. [Waitress options](https://docs.pylonsproject.org/projects/waitress/en/latest/arguments.html) · [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
6. Verify sign-in and logout, upload limits for the college's largest multi-file batch, private media denial, publication/download authorization, shared rate limiting and restart behavior. The proxy-to-app request body limit is 33 MiB including form overhead. Under cache failure, new sign-ins return 503. Monitor 429/503 rates and measure concurrent imports, OCR latency and database usage on the intended hardware. HSTS covers the configured hostname. Django warnings W005 and W021 concern subdomains and browser preloading. Both require a domain-wide decision before enabling.

## Backup, recovery and rollback

1. Before an authorized release, quiesce imports and other writes for a consistent database **and media** backup. Use the authorized backup identity and approved encrypted backup procedure. Include all tables, binary values and protection triggers. For a MySQL logical dump use `--single-transaction --no-tablespaces --set-gtid-purged=OFF --hex-blob --triggers`. Include routines and events if present. Keep passwords out of command arguments and do not stage plaintext college dumps in shared folders.
2. Back up private uploads, protected configuration, and the release/dependency manifest. Record file hashes, schema version, trigger definitions and required definer grants. Keep an access-controlled off-host encrypted copy and verify that the recovery identity can decrypt it. Windows current-user-bound encryption requires an appropriate identity/key recovery plan.
3. Restore to a new isolated instance. Verify all tables and original records, foreign keys, all eight trigger definitions and their minimum-privilege definers. Restore and hash-check the private PDFs. With the restricted application identity, check account permissions, archived versions and a previously published PDF. Record recovery time and backup age against college-approved targets.
4. For rollback, pause writes and preserve the failed release for investigation. Switch back to the previous application release only if it is compatible with the database. A live restore or migration reversal requires explicit approval after an isolated rehearsal and an assessment of records created since backup.

## Repeat the isolated checks

Run from the project root with the project virtual environment. The MySQL verifier requires the Windows MySQL Server 8.0 binaries in their standard Program Files location and temporary workspace disk space. It creates a disposable loopback instance and synthetic records.

```powershell
.\.venv\Scripts\python.exe manage.py test --settings=config.test_settings
.\.venv\Scripts\python.exe deploy/verify_mysql.py
```

Public rollout requires explicit approval, a verified backup, a staging smoke test under the intended service identities and an agreed maintenance window.
