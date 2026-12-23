import core.models
import core.db_protection
import core.time
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        # دور التشغيل يقرأ ويكتب ما ينشئه المالك (D45). يسبق كل جدول.
        migrations.RunPython(core.db_protection.grant_runtime_defaults, migrations.RunPython.noop),
        migrations.CreateModel(
            name='User',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('password', models.CharField(max_length=128, verbose_name='password')),
                ('last_login', models.DateTimeField(blank=True, null=True, verbose_name='last login')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('username', models.CharField(max_length=150, unique=True)),
                ('full_name', models.CharField(max_length=200)),
                ('role', models.CharField(blank=True, choices=[('SYS_ADMIN', 'مدير النظام'), ('DEAN', 'العميد'), ('VICE_DEAN', 'الوكيل'), ('FINANCE_MANAGER', 'المدير المالي'), ('INTERNAL_AUDITOR', 'المراجع الداخلي'), ('TREASURER', 'أمين الخزينة'), ('EXPENSE_CLERK', 'موظف المصروفات'), ('PAYROLL_CLERK', 'معدّ الرواتب'), ('REVENUE_CLERK', 'موظف الإيرادات'), ('VIEWER', 'قراءة فقط')], max_length=32, null=True)),
                ('is_active', models.BooleanField(default=True)),
                ('is_deputy', models.BooleanField(default=False)),
                ('must_change_password', models.BooleanField(default=False)),
                ('reserve_committee_member', models.BooleanField(default=False)),
                ('ui_theme', models.CharField(choices=[('SYSTEM', 'إعداد الجهاز'), ('LIGHT', 'فاتح'), ('DARK', 'داكن')], default='SYSTEM', max_length=8)),
                ('failed_login_count', models.PositiveSmallIntegerField(default=0)),
                ('locked_until', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'db_table': 'core_user',
            },
            managers=[
                ('objects', core.models.UserManager()),
            ],
        ),
        migrations.CreateModel(
            name='WorkerHeartbeat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('name', models.CharField(max_length=64, unique=True)),
                ('beat_at', models.DateTimeField()),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='Job',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('kind', models.CharField(max_length=64)),
                ('payload', models.JSONField(blank=True, default=dict)),
                ('status', models.CharField(choices=[('QUEUED', 'Queued'), ('RUNNING', 'Running'), ('DONE', 'Done'), ('FAILED', 'Failed')], default='QUEUED', max_length=8)),
                ('attempts', models.PositiveIntegerField(default=0)),
                ('max_attempts', models.PositiveIntegerField(default=5)),
                ('error', models.TextField(blank=True, default='')),
                ('locked_at', models.DateTimeField(blank=True, null=True)),
                ('run_after', models.DateTimeField(blank=True, null=True)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'indexes': [models.Index(fields=['status', 'id'], name='core_job_status_d3df32_idx')],
            },
        ),
        migrations.CreateModel(
            name='OrgSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('name', models.CharField(blank=True, default='', max_length=200)),
                ('logo', models.CharField(blank=True, default='', max_length=300)),
                ('base_currency_label', models.CharField(blank=True, default='', max_length=40)),
                ('ocr_provider', models.CharField(default='manual', max_length=32)),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('id', 1)), name='orgsettings_singleton')],
            },
        ),
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('acting_for', models.BigIntegerField(blank=True, db_column='acting_for_id', null=True)),
                ('action', models.CharField(max_length=64)),
                ('object_type', models.CharField(max_length=64)),
                ('object_id', models.CharField(blank=True, default='', max_length=64)),
                ('before', models.JSONField(blank=True, null=True)),
                ('after', models.JSONField(blank=True, null=True)),
                ('at', models.DateTimeField()),
                ('ip', models.GenericIPAddressField(blank=True, null=True)),
                ('prev_hash', models.CharField(max_length=64)),
                ('hash', models.CharField(max_length=64, unique=True)),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['object_type', 'object_id'], name='core_auditl_object__42e4a9_idx')],
            },
        ),
        migrations.CreateModel(
            name='Notification',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('kind', models.CharField(max_length=64)),
                ('title', models.CharField(max_length=200)),
                ('body', models.TextField(blank=True, default='')),
                ('link', models.CharField(blank=True, default='', max_length=300)),
                ('read_at', models.DateTimeField(blank=True, null=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='notifications', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['user', 'read_at'], name='core_notifi_user_id_bd2d4b_idx')],
            },
        ),
    ]
