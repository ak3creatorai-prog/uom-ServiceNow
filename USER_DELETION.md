# Admin user deletion

The Manage User dialog includes **Delete user and Supabase login**.

- Requires an authenticated ADMIN, CSRF token, email confirmation, and browser confirmation.
- Self-deletion and removal of the last active ADMIN are prohibited.
- All active assigned incidents and service requests must be reassigned first.
- Application access is disabled and committed before the Supabase Auth Admin delete request.
- On remote failure, the user stays inactive; the action can be retried. Check server logs for the affected application user UUID.
- On remote success, `ims.app_users.auth_user_id` is set to NULL. Historical application records remain intact.
- The removed account cannot be reactivated. Invite a new account only after planning how to handle the retained unique email/username. Do not delete `ims.app_users` records.
- Supabase Auth deletion may not immediately invalidate already issued access tokens at the provider; application session checks revoke app access because `is_active=False`.

## Deployment

1. Back up the application and database. Merge the updated `app/admin_management.py` and `app/templates/manage_users.html` files.
2. Ensure `SUPABASE_SECRET_KEY` is a valid server-side key with Auth Admin privileges. Never expose it in templates or logs.
3. Run existing tests and test deletion in staging first (ordinary Agent, last Admin, self-delete, active assignments, Supabase failure, successful deletion).
4. Commit and push to GitHub, then deploy through Vercel.
5. No Alembic migration is required.

Note: The application retains the user's unique email and username for historical identity. A new invitation with the same email will be blocked until a separate audited account-replacement process is designed.
