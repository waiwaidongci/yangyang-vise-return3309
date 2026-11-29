from enum import StrEnum


class Role(StrEnum):
    ADMIN = 'admin'
    ANALYST = 'analyst'
    INSPECTOR = 'inspector'
    VIEWER = 'viewer'


class RunStatus(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'


class Decision(StrEnum):
    APPROVED = 'approved'
    REJECTED = 'rejected'


class TrialStatus(StrEnum):
    OPEN = 'open'          # 已建盲测，预测尚未全部锁定
    LOCKED = 'locked'      # 两套模型对同一批盲测预测均已锁定，等待拆检
    REVEALED = 'revealed'  # 已揭晓拆检结论，对比可读


class Finding(StrEnum):
    FAULT = 'fault'        # 拆检确认存在卡滞/基准等异常
    NORMAL = 'normal'      # 拆检确认正常
