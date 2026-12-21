"""comken/exceptions/__init__.py — comken の例外体系。

ComkenError
├── SiteOwnerRequiredError          SiteBase / SalesforceBase に OWNER が未設定
├── LoggingAlreadyConfiguredError   root logger が設定済み
├── LoggingConflictError            root logger に他ライブラリの handler が混ざっている
├── LogRootNotConfiguredError       LoggerSite の LOG_ROOT が未設定
├── ComkenFileNotFoundError         ファイルまたはフォルダが見つからない
├── FileNotWritableError            ファイルを保存できなかった
├── UnsupportedFileSuffixError
├── FileDeletionError
├── FileSuffixMissingError
├── AccessError
├── OutlookError
├── TeamsError
├── ExcelError
│   ├── ExcelApplicationNotAvailableError
│   └── SheetNotFoundError
├── CSVError
├── CredentialError
│   ├── CredentialNotFoundError
│   └── PasswordRejectedError
├── SalesforceError
│   ├── SalesforceAuthError
│   ├── SalesforceRequestError
│   ├── SalesforceInsertError
│   ├── SalesforceInsertStoppedError
│   ├── SalesforceReportTruncatedError
│   ├── SalesforceReportFormatError
│   ├── SalesforceReportAccessDeniedError
│   └── SalesforceReportIDNotFoundError
├── BrowserError
│   ├── ElementNotFoundError
│   └── LoginFailedError
├── InvalidColumnError
├── TableError
│   ├── InvalidTableInputError
│   ├── TableColumnNotFoundError
│   └── TableDuplicateKeyError
├── ColumnNotFoundError
│   ├── ExcelColumnNotFoundError
│   └── TransferSourceColumnNotFoundError
├── ConfigError
│   ├── ConfigCreatedError
│   └── ConfigKeyNotFoundError
├── StateError
├── WindowNotFoundError
├── HolidayError
│   └── WorkdayNotFoundError
├── DownloaderError
│   ├── HistoryWriteError
│   ├── HistoryLockTimeoutError
│   └── ReportNotDownloadedError

カテゴリ基底クラスはまとめて捕捉するためにも使うが、対処が同じ失敗には
メッセージを添えて直接送出する（個別の例外を足すのは、対処が違うときだけ）。
"""

from comken.exceptions.base import (
    ComkenError,
    SiteOwnerRequiredError,
)
from comken.exceptions.config import (
    ConfigCreatedError,
    ConfigError,
    ConfigKeyNotFoundError,
    CredentialError,
    CredentialNotFoundError,
    PasswordRejectedError,
)
from comken.exceptions.dates import HolidayError, WorkdayNotFoundError
from comken.exceptions.downloader import (
    DownloaderError,
    HistoryLockTimeoutError,
    HistoryWriteError,
    ReportNotDownloadedError,
)
from comken.exceptions.files import (
    ComkenFileNotFoundError,
    CSVError,
    FileDeletionError,
    FileNotWritableError,
    FileSuffixMissingError,
    LoggingAlreadyConfiguredError,
    LoggingConflictError,
    LogRootNotConfiguredError,
    StateError,
    UnsupportedFileSuffixError,
)
from comken.exceptions.office import (
    AccessError,
    ExcelApplicationNotAvailableError,
    ExcelError,
    OutlookError,
    SheetNotFoundError,
    WindowNotFoundError,
)
from comken.exceptions.tables import (
    ColumnNotFoundError,
    ExcelColumnNotFoundError,
    InvalidColumnError,
    InvalidTableInputError,
    TableColumnNotFoundError,
    TableDuplicateKeyError,
    TableError,
    TransferSourceColumnNotFoundError,
)
from comken.exceptions.web import (
    BrowserError,
    ElementNotFoundError,
    LoginFailedError,
    SalesforceAuthError,
    SalesforceError,
    SalesforceInsertError,
    SalesforceInsertStoppedError,
    SalesforceReportAccessDeniedError,
    SalesforceReportFormatError,
    SalesforceReportIDNotFoundError,
    SalesforceReportTruncatedError,
    SalesforceRequestError,
    TeamsError,
)

__all__ = [
    "ComkenError",
    "SiteOwnerRequiredError",
    "AccessError",
    "ExcelError",
    "ExcelApplicationNotAvailableError",
    "SheetNotFoundError",
    "CSVError",
    "ColumnNotFoundError",
    "ExcelColumnNotFoundError",
    "TransferSourceColumnNotFoundError",
    "InvalidColumnError",
    "ConfigError",
    "ConfigCreatedError",
    "ConfigKeyNotFoundError",
    "ComkenFileNotFoundError",
    "FileNotWritableError",
    "UnsupportedFileSuffixError",
    "FileDeletionError",
    "FileSuffixMissingError",
    "OutlookError",
    "TeamsError",
    "CredentialError",
    "CredentialNotFoundError",
    "PasswordRejectedError",
    "SalesforceError",
    "SalesforceAuthError",
    "SalesforceRequestError",
    "SalesforceInsertError",
    "SalesforceInsertStoppedError",
    "SalesforceReportTruncatedError",
    "SalesforceReportFormatError",
    "SalesforceReportAccessDeniedError",
    "SalesforceReportIDNotFoundError",
    "BrowserError",
    "ElementNotFoundError",
    "LoginFailedError",
    "StateError",
    "HolidayError",
    "WorkdayNotFoundError",
    "DownloaderError",
    "HistoryWriteError",
    "HistoryLockTimeoutError",
    "ReportNotDownloadedError",
    "TableError",
    "InvalidTableInputError",
    "TableColumnNotFoundError",
    "TableDuplicateKeyError",
    "LoggingAlreadyConfiguredError",
    "LoggingConflictError",
    "LogRootNotConfiguredError",
    "WindowNotFoundError",
]
