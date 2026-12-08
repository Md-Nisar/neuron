-- Regions and the state-to-region mapping (added; DG-01.01). East is the Census Northeast and
-- South Atlantic divisions, Central the Midwest and the two South Central divisions, West the
-- Census West. Everything else, and a blank state, is OTHER.
INSERT INTO acme.regions VALUES
  ('EAST', 'East'), ('CENTRAL', 'Central'), ('WEST', 'West'),
  ('OTHER', 'Territories, military addresses and unknown');

INSERT INTO acme.states (state_code, region_id)
SELECT s, 'EAST' FROM unnest(ARRAY['CT','ME','MA','NH','RI','VT','NJ','NY','PA','DE','DC','FL',
  'GA','MD','NC','SC','VA','WV']) s
UNION ALL
SELECT s, 'CENTRAL' FROM unnest(ARRAY['IL','IN','IA','KS','MI','MN','MO','NE','ND','OH','SD','WI',
  'AL','KY','MS','TN','AR','LA','OK','TX']) s
UNION ALL
SELECT s, 'WEST' FROM unnest(ARRAY['AK','AZ','CA','CO','HI','ID','MT','NV','NM','OR','UT','WA',
  'WY']) s
UNION ALL
SELECT s, 'OTHER' FROM unnest(ARRAY['PR','GU','VI','AS','MP','AA','AE','AP','FM','MH','PW',
  'UNITED STATES MINOR OUTLYING ISLANDS']) s;
