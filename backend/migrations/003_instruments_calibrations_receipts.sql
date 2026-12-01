CREATE TABLE instruments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE CHECK (char_length(name) BETWEEN 1 AND 96),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE calibrations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    instrument_id bigint NOT NULL REFERENCES instruments(id),
    lightness_low double precision NOT NULL,
    lightness_high double precision NOT NULL,
    green_red_low double precision NOT NULL,
    green_red_high double precision NOT NULL,
    blue_yellow_low double precision NOT NULL,
    blue_yellow_high double precision NOT NULL,
    note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 280),
    posted_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES users(id),
    CHECK (lightness_low <= lightness_high),
    CHECK (green_red_low <= green_red_high),
    CHECK (blue_yellow_low <= blue_yellow_high)
);
CREATE TABLE receipts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    instrument_id bigint NOT NULL REFERENCES instruments(id),
    calibration_id bigint NOT NULL REFERENCES calibrations(id),
    acceptance_limit integer NOT NULL CHECK (acceptance_limit >= 0),
    out_of_line_count integer NOT NULL CHECK (out_of_line_count >= 0),
    observation_count integer NOT NULL CHECK (observation_count >= 1),
    state text NOT NULL DEFAULT 'accepted' CHECK (state IN ('accepted','held','released')),
    basis jsonb NOT NULL,
    held jsonb,
    reverification jsonb,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    held_at timestamptz,
    released_at timestamptz,
    CHECK (out_of_line_count <= observation_count),
    CHECK (state <> 'held' OR (held IS NOT NULL AND held_at IS NOT NULL)),
    CHECK (state <> 'released' OR released_at IS NOT NULL)
);
CREATE INDEX calibrations_instrument ON calibrations (instrument_id, id DESC);
CREATE INDEX receipts_instrument_state ON receipts (instrument_id, state, id);
CREATE INDEX receipts_run ON receipts (run_id, id);
CREATE INDEX receipts_dataset ON receipts (dataset_id, id);
