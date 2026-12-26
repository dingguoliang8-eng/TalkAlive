ALTER TABLE avatars ADD COLUMN default_emotion_profile_json TEXT DEFAULT NULL;
ALTER TABLE roles ADD COLUMN emotion_override_json TEXT DEFAULT NULL;
