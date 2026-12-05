from datetime import datetime, timezone
import os

from flask import Flask, abort, render_template, request, send_file

from archive import Archive


def create_app(data=None):
    app = Flask(__name__)
    archive = Archive(data or os.environ.get("BIRD_MONITOR_DATA", "data"))

    @app.template_filter("utc")
    def utc(timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    @app.get("/")
    def index():
        page = max(1, request.args.get("page", default=1, type=int))
        if page > 1_000_000:
            abort(404)
        birds_only = request.args.get("birds") == "1"
        with archive.connect() as db:
            clips = db.execute("""
                SELECT c.*, COUNT(d.id) AS hits, MAX(d.confidence) AS best
                FROM clips c LEFT JOIN detections d ON c.id = d.clip_id
                GROUP BY c.id HAVING COUNT(d.id) > 0 OR ?
                ORDER BY c.started DESC, c.id DESC LIMIT 26 OFFSET ?
            """, (not birds_only, 25 * (page - 1))).fetchall()
        return render_template("index.html", clips=clips[:25], page=page,
                               more=len(clips) > 25, birds_only=birds_only)

    @app.get("/recordings/<clip_id>")
    def recording(clip_id):
        with archive.connect() as db:
            clip = db.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
            if clip is None:
                abort(404)
            events = [dict(row) for row in db.execute(
                "SELECT * FROM detections WHERE clip_id = ? ORDER BY offset, id", (clip_id,))]
        return render_template("recording.html", clip=clip, events=events)

    @app.get("/recordings/<clip_id>/video")
    def video(clip_id):
        with archive.connect() as db:
            if not db.execute("SELECT 1 FROM clips WHERE id = ?", (clip_id,)).fetchone():
                abort(404)
        try:
            return send_file(archive.path(clip_id), mimetype="video/mp4", conditional=True)
        except FileNotFoundError:
            abort(404)

    return app
