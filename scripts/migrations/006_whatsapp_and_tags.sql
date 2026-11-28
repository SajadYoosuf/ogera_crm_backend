-- WhatsApp core + tags, per tenant schema. Safe to run more than once.
-- Run on a LOCAL copy first, then once per tenant on live (after you have checked the local result).
-- Change the schema on the next line for each tenant: ventino, nexus_demo.
SET search_path TO ventino;

-- ============================================================================
-- PRE-CHECKS: each must return 0 before the script changes anything
-- ============================================================================

-- Tag names longer than 40 characters or containing a comma
SELECT COUNT(*) AS tags_too_long
  FROM leads l CROSS JOIN LATERAL unnest(l.tags) AS t(name)
 WHERE length(btrim(t.name)) > 40 OR btrim(t.name) LIKE '%,%';

-- Duplicate WhatsApp message ids (the unique index below would fail)
SELECT COUNT(*) AS duplicate_wamids FROM (
  SELECT wamid FROM whatsapp_messages WHERE wamid IS NOT NULL
   GROUP BY wamid HAVING COUNT(*) > 1
) d;

-- Message template ids that point to no template (the foreign key below would fail)
SELECT COUNT(*) AS orphan_template_ids
  FROM whatsapp_messages m
 WHERE m.template_id IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM whatsapp_templates t WHERE t.id = m.template_id);

-- ============================================================================
-- TAGS (leads and contacts)
-- ============================================================================

CREATE TABLE IF NOT EXISTS tags (
  id          BIGSERIAL PRIMARY KEY,
  name        VARCHAR(40) NOT NULL,
  name_key    VARCHAR(40) NOT NULL UNIQUE,            -- lower(trim(name)), used for uniqueness
  colour      VARCHAR(7)  NOT NULL DEFAULT '#16A34A',
  created_by  BIGINT REFERENCES employees(id) ON DELETE SET NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS lead_tags (
  lead_id BIGINT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  tag_id  BIGINT NOT NULL REFERENCES tags(id)  ON DELETE CASCADE,
  PRIMARY KEY (lead_id, tag_id)
);

CREATE TABLE IF NOT EXISTS contact_tags (
  contact_id BIGINT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
  tag_id     BIGINT NOT NULL REFERENCES tags(id)     ON DELETE CASCADE,
  PRIMARY KEY (contact_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_lead_tags_tag    ON lead_tags (tag_id);
CREATE INDEX IF NOT EXISTS idx_contact_tags_tag ON contact_tags (tag_id);

-- Backfill: one tag per distinct name, ignoring case and spaces at the ends
INSERT INTO tags (name, name_key)
SELECT MIN(btrim(t.name)), lower(btrim(t.name))
  FROM leads l CROSS JOIN LATERAL unnest(l.tags) AS t(name)
 WHERE btrim(t.name) <> ''
 GROUP BY lower(btrim(t.name))
ON CONFLICT (name_key) DO NOTHING;

-- Link each lead to its tags through the foreign keys
INSERT INTO lead_tags (lead_id, tag_id)
SELECT DISTINCT l.id, tg.id
  FROM leads l
  CROSS JOIN LATERAL unnest(l.tags) AS t(name)
  JOIN tags tg ON tg.name_key = lower(btrim(t.name))
 WHERE btrim(t.name) <> ''
ON CONFLICT DO NOTHING;

-- leads.tags stays until the new code is live everywhere; drop it in a later release.

-- ============================================================================
-- WHATSAPP
-- ============================================================================

-- A1. whatsapp_config: new columns
ALTER TABLE whatsapp_config
  ADD COLUMN IF NOT EXISTS connection_mode     VARCHAR(10) NOT NULL DEFAULT 'manual',  -- manual | embedded
  ADD COLUMN IF NOT EXISTS registered_at       TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS subscribed_at       TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS welcome_template    VARCHAR(100),
  ADD COLUMN IF NOT EXISTS welcome_language    VARCHAR(10) DEFAULT 'en_US',
  ADD COLUMN IF NOT EXISTS welcome_header_url  TEXT;

-- A2. whatsapp_conversations: one thread per WhatsApp number
CREATE TABLE IF NOT EXISTS whatsapp_conversations (
  id                 BIGSERIAL PRIMARY KEY,
  wa_phone           VARCHAR(20)  NOT NULL UNIQUE,     -- E.164 digits, no '+'
  profile_name       VARCHAR(150),
  lead_id            BIGINT REFERENCES leads(id)     ON DELETE SET NULL,
  contact_id         BIGINT REFERENCES contacts(id)  ON DELETE SET NULL,
  status             VARCHAR(10) NOT NULL DEFAULT 'open',   -- open | pending | closed
  assigned_to        BIGINT REFERENCES employees(id) ON DELETE SET NULL,
  unread_count       INTEGER     NOT NULL DEFAULT 0,
  last_message_text  TEXT,
  last_message_at    TIMESTAMPTZ,
  last_inbound_at    TIMESTAMPTZ,                       -- drives the 24-hour window
  created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_wa_conv_last     ON whatsapp_conversations (last_message_at DESC);
CREATE INDEX IF NOT EXISTS idx_wa_conv_lead     ON whatsapp_conversations (lead_id);
CREATE INDEX IF NOT EXISTS idx_wa_conv_assigned ON whatsapp_conversations (assigned_to);

-- A3. whatsapp_messages: conversation link, media, receipts, failures, template link
ALTER TABLE whatsapp_messages
  ALTER COLUMN lead_id DROP NOT NULL,
  ADD COLUMN IF NOT EXISTS conversation_id BIGINT REFERENCES whatsapp_conversations(id) ON DELETE CASCADE,
  ADD COLUMN IF NOT EXISTS is_read         BOOLEAN,                 -- exists in ventino only; unused
  ADD COLUMN IF NOT EXISTS template_id     BIGINT,
  ADD COLUMN IF NOT EXISTS template_params JSONB,
  ADD COLUMN IF NOT EXISTS media_id        VARCHAR(100),            -- Meta media id
  ADD COLUMN IF NOT EXISTS media_path      TEXT,                    -- our stored copy
  ADD COLUMN IF NOT EXISTS media_mime      VARCHAR(100),
  ADD COLUMN IF NOT EXISTS media_filename  VARCHAR(255),
  ADD COLUMN IF NOT EXISTS reply_to_wamid  VARCHAR(100),
  ADD COLUMN IF NOT EXISTS error_code      VARCHAR(20),
  ADD COLUMN IF NOT EXISTS error_message   TEXT,
  ADD COLUMN IF NOT EXISTS sent_at         TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS delivered_at    TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS read_at         TIMESTAMPTZ;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
     WHERE conrelid = 'whatsapp_messages'::regclass
       AND conname = 'whatsapp_messages_template_id_fkey'
  ) THEN
    ALTER TABLE whatsapp_messages
      ADD CONSTRAINT whatsapp_messages_template_id_fkey
      FOREIGN KEY (template_id) REFERENCES whatsapp_templates(id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_wa_msg_wamid ON whatsapp_messages (wamid) WHERE wamid IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_wa_msg_conv ON whatsapp_messages (conversation_id, created_at);

-- A4. whatsapp_pending_statuses: receipts that arrive before their message is saved (no foreign key, by design)
CREATE TABLE IF NOT EXISTS whatsapp_pending_statuses (
  wamid          VARCHAR(100) PRIMARY KEY,
  status         VARCHAR(20)  NOT NULL,
  error_code     VARCHAR(20),
  error_message  TEXT,
  occurred_at    TIMESTAMPTZ  NOT NULL,
  created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- A5. whatsapp_message_reactions
CREATE TABLE IF NOT EXISTS whatsapp_message_reactions (
  id           BIGSERIAL PRIMARY KEY,
  message_id   BIGINT NOT NULL REFERENCES whatsapp_messages(id) ON DELETE CASCADE,
  emoji        VARCHAR(16) NOT NULL,
  direction    VARCHAR(4)  NOT NULL,                 -- in | out
  employee_id  BIGINT REFERENCES employees(id) ON DELETE SET NULL,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (message_id, direction)
);

-- A6. whatsapp_quick_replies
CREATE TABLE IF NOT EXISTS whatsapp_quick_replies (
  id          BIGSERIAL PRIMARY KEY,
  title       VARCHAR(100) NOT NULL,
  shortcut    VARCHAR(30)  NOT NULL UNIQUE,          -- typed after '/'
  body        TEXT         NOT NULL,
  created_by  BIGINT REFERENCES employees(id) ON DELETE SET NULL,
  created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- A7. whatsapp_broadcasts and recipients
CREATE TABLE IF NOT EXISTS whatsapp_broadcasts (
  id               BIGSERIAL PRIMARY KEY,
  name             VARCHAR(150) NOT NULL,
  template_id      BIGINT NOT NULL REFERENCES whatsapp_templates(id) ON DELETE RESTRICT,
  params           JSONB,                            -- per-variable mapping: fixed text or a field name
  status           VARCHAR(12) NOT NULL DEFAULT 'draft',   -- draft | scheduled | sending | paused | done | failed
  scheduled_at     TIMESTAMPTZ,
  total_count      INTEGER NOT NULL DEFAULT 0,
  sent_count       INTEGER NOT NULL DEFAULT 0,
  delivered_count  INTEGER NOT NULL DEFAULT 0,
  read_count       INTEGER NOT NULL DEFAULT 0,
  failed_count     INTEGER NOT NULL DEFAULT 0,
  created_by       BIGINT REFERENCES employees(id) ON DELETE SET NULL,
  started_at       TIMESTAMPTZ,
  finished_at      TIMESTAMPTZ,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS whatsapp_broadcast_recipients (
  id             BIGSERIAL PRIMARY KEY,
  broadcast_id   BIGINT NOT NULL REFERENCES whatsapp_broadcasts(id) ON DELETE CASCADE,
  wa_phone       VARCHAR(20) NOT NULL,
  lead_id        BIGINT REFERENCES leads(id)    ON DELETE SET NULL,
  contact_id     BIGINT REFERENCES contacts(id) ON DELETE SET NULL,
  params         JSONB,                              -- resolved values for this person
  status         VARCHAR(12) NOT NULL DEFAULT 'queued',  -- queued | sent | delivered | read | failed
  wamid          VARCHAR(100),
  error_message  TEXT,
  sent_at        TIMESTAMPTZ,
  UNIQUE (broadcast_id, wa_phone)
);
CREATE INDEX IF NOT EXISTS idx_wa_bc_rcpt_wamid ON whatsapp_broadcast_recipients (wamid);

-- ============================================================================
-- DATA
-- ============================================================================

-- C1. Admin and manager get the WhatsApp settings permission.
-- roles.permissions is jsonb on some tenant schemas (ventino) and json on others (nexus_demo), and
-- json has no || operator, so the update is chosen by the column's type. The column keeps its type.
DO $$
DECLARE
  perm_type text;
BEGIN
  SELECT data_type INTO perm_type
    FROM information_schema.columns
   WHERE table_schema = current_schema() AND table_name = 'roles' AND column_name = 'permissions';
  IF perm_type = 'jsonb' THEN
    UPDATE roles SET permissions = permissions || '{"whatsapp_settings":"crud"}'::jsonb
     WHERE slug IN ('admin', 'manager');
  ELSIF perm_type = 'json' THEN
    UPDATE roles SET permissions = (permissions::jsonb || '{"whatsapp_settings":"crud"}'::jsonb)::json
     WHERE slug IN ('admin', 'manager');
  ELSE
    RAISE EXCEPTION 'roles.permissions is %, expected json or jsonb', perm_type;
  END IF;
END $$;

-- C2. One conversation per phone number that already has messages, linked to its lead
INSERT INTO whatsapp_conversations (wa_phone, lead_id, last_message_at, last_inbound_at)
SELECT regexp_replace(l.phone, '\D', '', 'g'), l.id, MAX(m.created_at),
       MAX(m.created_at) FILTER (WHERE m.direction = 'in')
  FROM whatsapp_messages m
  JOIN leads l ON l.id = m.lead_id
 GROUP BY l.id, l.phone
ON CONFLICT (wa_phone) DO NOTHING;

UPDATE whatsapp_messages m
   SET conversation_id = c.id
  FROM whatsapp_conversations c
 WHERE c.lead_id = m.lead_id AND m.conversation_id IS NULL;

UPDATE whatsapp_conversations c
   SET unread_count = (
     SELECT COUNT(*) FROM whatsapp_messages m
      WHERE m.conversation_id = c.id AND m.direction = 'in' AND m.status <> 'read'
   );

-- C3. Welcome template settings move from .env into the tenant row (ventino only; fill in the values from .env)
-- UPDATE whatsapp_config SET welcome_template = '<value>', welcome_language = '<value>';

-- C4. Starter quick replies (edit freely in Settings)
INSERT INTO whatsapp_quick_replies (title, shortcut, body) VALUES
  ('Greeting',   'hi',       'Hello! Thanks for contacting us. How can we help you today?'),
  ('Price list', 'price',    'Here is our latest price list. Let us know which product you are interested in.'),
  ('Location',   'location', 'You can find us here: <address>. We are open Mon–Sat, 9am–6pm.'),
  ('Thank you',  'thanks',   'Thank you! Our team will get back to you shortly.')
ON CONFLICT (shortcut) DO NOTHING;
