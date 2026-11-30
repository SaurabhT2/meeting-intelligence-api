-- Synthetic identities used only by the ephemeral local acceptance database.
insert into auth.users (
    id, instance_id, aud, role, email, encrypted_password,
    email_confirmed_at, raw_app_meta_data, raw_user_meta_data, created_at, updated_at
) values
(
    '11111111-1111-4111-8111-111111111111',
    '00000000-0000-0000-0000-000000000000',
    'authenticated','authenticated','acceptance-owner@example.test','',
    now(),'{ "provider":"email", "providers":["email"] }'::jsonb,
    '{ "automation_fixture":true }'::jsonb,now(),now()
),
(
    '22222222-2222-4222-8222-222222222222',
    '00000000-0000-0000-0000-000000000000',
    'authenticated','authenticated','acceptance-other@example.test','',
    now(),'{ "provider":"email", "providers":["email"] }'::jsonb,
    '{ "automation_fixture":true }'::jsonb,now(),now()
)
on conflict (id) do nothing;
