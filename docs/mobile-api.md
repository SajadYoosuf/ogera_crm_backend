# Mobile API: login, password reset, field check-in and live location

Base path: `/api/v1`. Every authenticated call sends `Authorization: Bearer <access_token>`.
Only the endpoints the employee mobile app needs are listed here.

## 1. Login

### `POST /api/v1/auth/login`

Request:

```json
{ "email": "name@company.com", "password": "..." }
```

Response `200`:

```json
{
  "access_token": "...",
  "token_type": "bearer",
  "company": { "id": 1, "name": "...", "logo_url": null, "status": "...", "created_at": "...", "updated_at": "..." },
  "employee": { "...": "employee profile, including role_slug" }
}
```

Errors:
- `401` "Invalid email or password"
- `401` / `403` for locked or deactivated accounts (see `routes/auth.py`)
- `503` when the database is unavailable

The token carries the tenant schema. The app stores it and sends it on every call after this.

### `GET /api/v1/auth/me`

Returns `{ company, employee }` for the signed-in user. Call this on app start to check the token is still valid.

## 2. Password reset

Three steps. Each uses only the email, and the reset token from step 2 is used in step 3.

### Step 1: `POST /api/v1/auth/password-reset/request`

```json
{ "email": "name@company.com" }
```

Sends a 6-digit code to the employee's own email. The response is the same for real and unknown emails, so the app must not show whether the account exists.

### Step 2: `POST /api/v1/auth/password-reset/verify`

```json
{ "email": "name@company.com", "code": "123456" }
```

`code` must be exactly 6 digits. Response:

```json
{ "reset_token": "...", "expires_in_seconds": <number> }
```

`expires_in_seconds` comes from the server's reset token lifetime, so read it from the response rather than hard-coding it.

An invalid or expired code returns an error. Show the server's `detail` text and offer "Request a new code".

### Step 3: `POST /api/v1/auth/password-reset/reset`

```json
{ "reset_token": "...", "new_password": "..." }
```

Response `200`: `{ "message": "Password updated. You can now log in with your new password." }`

An invalid or expired reset token returns an error. The app should show "Request a new link" and go back to step 1.

### Change password while signed in (optional)

`POST /api/v1/auth/change-password` with `{ "current_password", "new_password" }`.

## 3. Field check-in and check-out

Only `sales_executive` accounts may check in. Other roles get `403` on check-in.

### `GET /api/v1/attendance/today`

Returns today's record for the signed-in employee, or `null` if they have not checked in.

```json
{ "id": 12, "date": "2026-12-04", "checkin_at": "...", "checkout_at": null,
  "checkin_lat": 11.25, "checkin_lng": 75.78, "is_open": true }
```

Call this on every app open and foreground. Use it to decide whether to show "Start check-in" or "Check out", and whether to start tracking.

### `POST /api/v1/attendance/checkin`

```json
{ "latitude": 11.2588, "longitude": 75.7804 }
```

Both fields may be `null` when location permission is denied. Check-in must not wait for GPS.

- `201`: the new record (same shape as above)
- `403`: "Check-in is only available for field staff."
- `409`: "Already checked in today". Fetch `GET /attendance/today` and show that state.

### `POST /api/v1/attendance/checkout`

No body. Ends today's session.

- `200`: the updated record, with `checkout_at` set
- `404`: "No check-in found for today"
- `409`: "Already checked out today". Refresh state from `GET /attendance/today`.

On success, stop the location tracking service and remove its notification.

## 4. Live location: send my position

### `POST /api/v1/staff/location`

```json
{ "latitude": 11.2588, "longitude": 75.7804 }
```

Response `200`: `{ "ok": true, "throttled": false }`

- The server ignores a ping that arrives within 30 seconds of the last accepted one. It still returns `200`, with `"throttled": true`. The app does not need to retry.
- Send a ping when the device has moved 50 m or more from the last sent point, while a session is open.
- Tracking runs only while `GET /attendance/today` shows an open session. Do not send pings without one.

## 5. Live location: read my position

### `GET /api/v1/staff/location/me`

Returns the employee's last accepted position, or `null` if none has been sent:

```json
{ "latitude": 11.2588, "longitude": 75.7804, "recorded_at": "2026-12-04T05:12:00" }
```

Use it to show the last known location after a restart, before the first new ping.

### `GET /api/v1/staff/location/history?date=YYYY-MM-DD`

The employee's own accepted route for that date, oldest first:

```json
[ { "latitude": 11.2588, "longitude": 75.7804, "recordedAt": "...", "state": "saved" } ]
```

`date` must be `YYYY-MM-DD`, otherwise `422`.

## Notes

- Live map data for managers (`/staff/locations/live`, `/staff/locations/day-timeline`) and the attendance list (`/attendance/list`) are for admin and manager accounts only. The mobile app does not call them.
- These endpoints read and write the tenant tables `staff_attendance`, `staff_locations` and `staff_location_history`, along with `employees`. Those tables must exist in the tenant schema before the mobile app can use them. See `migrations/staff_location_attendance_ddl.sql`.
- Errors use `detail` for the message. Show that text to the user when it is a plain sentence.
