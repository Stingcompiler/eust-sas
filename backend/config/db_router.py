"""الترحيلات بدور المالك وحده (D45). التطبيق يقرأ ويكتب بدور app_rw."""


class OwnerMigratesRouter:
    def allow_migrate(self, db, app_label, model_name=None, **hints):
        return db == "owner"
