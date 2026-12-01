from app.core.config import get_settings
from app.storage.supabase import SupabaseStorage


def main() -> None:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required.")
    storage = SupabaseStorage(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.audio_storage_bucket,
    )
    storage.ensure_bucket(
        settings.audio_max_size_bytes,
        [
            "audio/mpeg",
            "audio/mp4",
            "audio/m4a",
            "audio/x-m4a",
            "audio/wav",
            "audio/x-wav",
            "audio/webm",
            "audio/ogg",
            "audio/flac",
            "audio/aac",
            "audio/3gpp",
            # Browser File.type commonly reports MP4 containers as video/mp4,
            # including recordings that contain only an audio stream.
            "video/mp4",
        ],
    )


if __name__ == "__main__":
    main()
