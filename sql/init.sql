CREATE TABLE IF NOT EXISTS candidats (
  id      SERIAL PRIMARY KEY,
  nom     TEXT NOT NULL,
  prenom  TEXT NOT NULL,
  email   TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
  id          SERIAL PRIMARY KEY,
  candidat_id INTEGER NOT NULL REFERENCES candidats(id) ON DELETE CASCADE,
  module      TEXT NOT NULL,
  note        NUMERIC(4,2) NOT NULL CHECK (note >= 0 AND note <= 20),
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (candidat_id, module)
);

INSERT INTO candidats (nom, prenom, email) VALUES
  ('Martin',  'Léa',    'lea.martin@exemple.com'),
  ('Benali',  'Yanis',  'yanis.benali@exemple.com'),
  ('Dupont',  'Camille','camille.dupont@exemple.com'),
  ('Nguyen',  'Thomas', 'thomas.nguyen@exemple.com'),
  ('Haddad',  'Sarah',  'sarah.haddad@exemple.com'),
  ('Leroy',   'Hugo',   'hugo.leroy@exemple.com')
ON CONFLICT (email) DO NOTHING;

INSERT INTO notes (candidat_id, module, note)
SELECT c.id, v.module, v.note
FROM (VALUES
  ('lea.martin@exemple.com',      'Docker',     16.5),
  ('lea.martin@exemple.com',      'Kubernetes', 14.0),
  ('lea.martin@exemple.com',      'OpenShift',  17.0),
  ('yanis.benali@exemple.com',    'Docker',     12.5),
  ('yanis.benali@exemple.com',    'Kubernetes', 11.0),
  ('camille.dupont@exemple.com',  'Docker',     18.0),
  ('camille.dupont@exemple.com',  'Tekton',     15.5),
  ('thomas.nguyen@exemple.com',   'Kubernetes',  9.5),
  ('thomas.nguyen@exemple.com',   'Monitoring', 10.5),
  ('sarah.haddad@exemple.com',    'OpenShift',  13.0)
) AS v(email, module, note)
JOIN candidats c ON c.email = v.email
ON CONFLICT (candidat_id, module) DO NOTHING;
