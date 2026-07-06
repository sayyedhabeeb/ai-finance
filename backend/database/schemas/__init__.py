"""
Database Schemas package.
"""

__all__ = ["init_database", "seed_demo_data"]


def __getattr__(name):
    if name in __all__:
        from backend.database.schemas.init_postgres import init_database, seed_demo_data

        exports = {
            "init_database": init_database,
            "seed_demo_data": seed_demo_data,
        }
        return exports[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
