"""Encrypted backups of the canonical data, and the way back (ADR-0032).

One *set* holds everything that cannot be computed again: the PostgreSQL database and the files in
object storage, as they were at one moment. The search index, the knowledge graph and the
community index are derived from them and are rebuilt instead of backed up.

How to use it: docs/operations/backup-and-restore.md.
"""
