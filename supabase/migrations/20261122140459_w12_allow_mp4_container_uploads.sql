-- Browsers commonly report audio-only .mp4 containers as video/mp4.
-- Keep the existing audio allow-list and add the MIME type emitted by File.type.
UPDATE storage.buckets
SET allowed_mime_types = CASE
    WHEN allowed_mime_types IS NULL THEN ARRAY['video/mp4']::text[]
    WHEN 'video/mp4' = ANY(allowed_mime_types) THEN allowed_mime_types
    ELSE array_append(allowed_mime_types, 'video/mp4')
END
WHERE id = 'meeting-audio';
