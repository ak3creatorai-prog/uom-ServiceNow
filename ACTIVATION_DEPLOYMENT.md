# User activation deployment

1. Back up Supabase PostgreSQL. Run `flask --app wsgi:app db upgrade` in a secure environment with the production DATABASE_URL; do not run migrations in Vercel build steps.
2. Deploy the application changes. Ensure Supabase Auth URL allowlist includes `https://uom-service-now.vercel.app/accept-invite`, and `PUBLIC_BASE_URL` matches the live HTTPS domain.
3. Verify custom SMTP and email limits; HTTP 429 means invitations may be rate limited.
4. Inactive users: Admin selects **Activate & Send Invite**. Existing Supabase identity receives recovery email; missing identity receives new invitation. Application stays inactive/pending until password setup is confirmed by Supabase.
5. Newly invited users now also start in Pending Activation. Test both invite and recovery email flows and login denial before password setup.
6. Deleted users (activation_status=DELETED) are excluded from directory; their historical application record is retained. They cannot be reactivated through this workflow.

**Operational caveats:** Supabase Auth and PostgreSQL are separate services. If password update succeeds but database commit fails, the user stays inactive and needs administrator intervention. An invitation can be sent even if the local database transaction fails; review logs before retrying. Existing user accounts remain ACTIVE/INACTIVE according to migration; no forced password reset for already active users.
