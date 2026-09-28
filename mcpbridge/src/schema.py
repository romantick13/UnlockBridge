# mcpbridge/schema.py — v1.2, Windows-only
FINAL_STATES = ("committed", "rejected_by_user", "conflict", "expired", "cancelled")
TOOLSET      = ("list_dir", "read_file", "stat", "search", "write_file", "mkdir")
READ_TOOLS   = ("list_dir", "read_file", "stat", "search")

AUTO_CREATE_BYTES = 64 * 1024      # auto-approve: только create ≤ 64 KiB
MAX_WRITE_BYTES   = 1 << 20        # 1 MiB
MAX_LINE          = 8192           # обрезка длинной строки
MAX_RESULT_BYTES  = 524288     # кап tool-result
MAX_COMPONENT     = 100
MAX_REL_PATH      = 200        
MAX_CREATED_DIRS_PER_WRITE = 5
READ_LIMIT_MAX    = 2000
DEFAULT_TTL       = 600.0
DEFAULT_BUDGETS   = {"max_commits": 20, "max_files": 50,
                     "max_dirs": 20, "max_bytes": 5 * 1024 * 1024}
# Platform: Windows-only. Directory metadata durability: not assumed.
# Reparse-point hardening: M5. Model contract path separator: '/'.