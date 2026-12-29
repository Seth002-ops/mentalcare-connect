# MECAC MASTER TO-DO LIST (v3.1)

## 🔴 PHASE 1: CRITICAL STABILIZATION (DO THIS NOW)
Goal: Make the live site work without crashing.

| ID | Task | Action Required | Status | Owner |
|---|---|---|---|---|
| P0-1 | Fix DB Schema Crash | Run SQL in Supabase Dashboard to add is_production_mode and Daraja columns to platform_config. | ⬜ TODO | You (Manual) |
| P0-2 | Implement Redis Fail-Open | Update backend/main.py rate limiter. If Redis is down/unreachable, allow traffic (do not return 429). | ✅ DONE | Agent |
| P0-3 | Enable Simulation Mode | Refactor /bookings endpoint. If is_production_mode == False, skip phone validation and auto-confirm booking. | ✅ DONE | Agent |
| P0-4 | Fix N+1 Queries | Refactor GET /therapists and GET /bookings/me using selectinload or subqueries to reduce DB hits. | 🟡 PARTIAL | Agent |
| P1-1 | Secure WebSocket Auth | Update frontend/src/components/Chat.js. Derive sender_type from JWT token, not hardcoded props. | ✅ DONE | Agent |
| P1-2 | Verify CORS Headers | Ensure backend/main.py allows origins: localhost:3000, Vercel URL, and Render URL. | ✅ DONE | Agent |
| P1-3 | Deploy & Test | Push changes to GitHub. Monitor Render logs for "Application startup complete." Test Login & Booking flow. | ⬜ TODO | You |

## 🟠 PHASE 2: TRUST & UX ENHANCEMENTS (NEXT SPRINT)
Goal: Mimic Jitunze's credibility while leveraging our tech advantage.

| ID | Task | Action Required | Status | Owner |
|---|---|---|---|---|
| P2-1 | Add Trust Badges | Add is_verified & license_body to User Model. Display Green "Verified" badge on Therapist Cards. | ⬜ TODO | Agent |
| P2-2 | Enhance Bios | Change bio column to Text. Allow Markdown rendering in frontend for narrative storytelling. | ⬜ TODO | Agent |
| P2-3 | Transparent Pricing UI | Show "Standard Rate" vs "Free/Subsidized" clearly in the Booking Modal before confirmation. | ⬜ TODO | Agent |
| P2-4 | Smart Matching Logic | Enhance AI Companion prompt to query /therapists?specialization=... based on user mood input. | ⬜ TODO | Agent |

## 🟡 PHASE 3: AGENTIC FINANCIAL OPS (MAFO) FOUNDATION
Goal: Build the infrastructure for intelligent payment handling.

| ID | Task | Action Required | Status | Owner |
|---|---|---|---|---|
| P3-1 | Design Payment Tables | Create payment_transactions table with idempotency_key, provider_ref, status, amount. | ⬜ TODO | Agent |
| P3-2 | Webhook Handler Skeleton | Build /webhooks/paystack (or daraja) endpoint that verifies signatures and ignores duplicate events. | ⬜ TODO | Agent |
| P3-3 | Reconciliation Service | Write atomic function: confirm_booking_if_paid(transaction_id). Used by both Webhook and Monitoring Agent. | ⬜ TODO | Agent |
| P3-4 | Payment Monitoring Cron | Set up Celery/Render Cron job to check "Pending" payments > 5 mins old and query provider API. | ⬜ TODO | Agent |

## 🟢 PHASE 4: SAFETY & COMMUNITY (FUTURE ROADMAP)
Goal: High-liability features requiring strict legal/ethical guardrails.

| ID | Task | Action Required | Status | Owner |
|---|---|---|---|---|
| P4-1 | Crisis Detection Agent | Implement NLP keyword scanning in chat messages. Create alerts table. | ⬜ TODO | Agent |
| P4-2 | Dead Man's Switch | Build escalation logic: If Alert unacknowledged > 3hrs -> Trigger Twilio Voice Call to Admin/Emergency Contact. | ⬜ TODO | Agent |
| P4-3 | Peer Circles (MVP) | Create moderated group chats by University. Gate access with "Listening Quiz". No private DMs yet. | ⬜ TODO | Agent |
| P4-4 | Security Audit Logs | Create security_logs table. Middleware to log all GET/POST requests to sensitive endpoints (/notes, /profile). | ⬜ TODO | Agent |

## 🚀 IMMEDIATE NEXT STEP
Copy the "MASTER PROMPT: Fix Critical Blockers" and paste it into your AI Agent (Cursor/Windsurf). Once the Agent finishes executing those code changes: You run the SQL manually in Supabase. You push the code. We verify the app is stable. Then we move to Phase 2 (Trust Badges).
