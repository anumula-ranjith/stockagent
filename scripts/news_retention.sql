-- Run once on the application's TimescaleDB database.
BEGIN;
CREATE OR REPLACE PROCEDURE public.prune_expired_news(job_id integer, config jsonb)
LANGUAGE plpgsql AS $$
DECLARE
    cutoff constant timestamptz := CURRENT_TIMESTAMP - interval '720 hours';
BEGIN
    IF to_regclass('public.news_items') IS NOT NULL THEN
        IF to_regclass('public.publisher_buzz') IS NOT NULL THEN
            DELETE FROM public.publisher_buzz_companies b USING public.news_items n
            WHERE b.news_item_id = n.id AND n.kind = 'headline' AND n.published_at < cutoff;
            DELETE FROM public.publisher_buzz b USING public.news_items n
            WHERE b.news_item_id = n.id AND n.kind = 'headline' AND n.published_at < cutoff;
        END IF;
        DELETE FROM public.news_items WHERE kind = 'headline' AND published_at < cutoff;
    END IF;
    DELETE FROM public.news WHERE published_at < cutoff;
END;
$$;
CALL public.prune_expired_news(NULL, NULL);
SELECT add_job('public.prune_expired_news', interval '1 hour')
WHERE NOT EXISTS (
    SELECT FROM timescaledb_information.jobs
    WHERE proc_schema = 'public' AND proc_name = 'prune_expired_news'
);
COMMIT;
