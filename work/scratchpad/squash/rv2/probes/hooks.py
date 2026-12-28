import sys, os
sys.path.insert(0, os.getcwd()); sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import squash_migrations as s
s.setup_django()
from django.db.models.signals import post_migrate, pre_migrate
print("post_migrate entries:", len(post_migrate.receivers), "shape:", [len(e) for e in post_migrate.receivers][:3])
print("project hooks found:", sorted(s.receivers(post_migrate) | s.receivers(pre_migrate)))
