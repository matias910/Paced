# Paced — Component inventory and React mapping
Snapshot from Figma's Foundations + Components page, 2026-12-12. Actual names and variants are source-derived; React names and groupings below are proposals. Each node links to its Figma definition. Multiple visual variants should share one implementation.

| Figma component | React proposal | Variant / role |
|---|---|---|
| [Button/Primary](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-60) | `Button` | variant=primary; Default/Hover/Pressed/Focus/Disabled/Loading |
| [Button/Secondary](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-122) | `Button` | variant=secondary; same states |
| [Button/Ghost](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-184) | `Button` | variant=ghost; same states |
| [Button/Destructive](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-246) | `Button` | variant=destructive; same states |
| [Button/Size](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-293) | `Button` | size=small/medium/large |
| [IconButton](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-340) | `IconButton` | Default/Hover/Focus/Disabled/Touch/Compact |
| [FloatingActionButton](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-378) | `FloatingActionButton` | Create action |
| [TextLink](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-382) | `TextLink` | Navigation/link |
| [Input](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-435) | `Input` | Default/Filled/Focus/Error/Disabled |
| [TextArea](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-469) | `TextArea` | Multiline text |
| [Select](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-471) | `Select` | Choice control |
| [Checkbox](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-500) | `Checkbox` | Off/On/Disabled |
| [PriorityBadge](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-531) | `PriorityBadge` | None/Low/Medium/High |
| [EffortBadge](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-557) | `EffortBadge` | None/Low/Medium/High |
| [StatusBadge](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-583) | `StatusBadge` | Pending/Completed/Overdue/Ongoing; derived display |
| [CategoryTag](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-601) | `CategoryTag` | Label + icon |
| [NavigationItem](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-617) | `NavigationItem` | Default/Selected/Hover |
| [CalendarDay](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-643) | `CalendarDay` | Default/Selected/Today/Disabled |
| [Sidebar](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-665) | `Sidebar` | Navigation and workspace counts |
| [TaskCompletion](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-704) | `TaskCompletion` | Pending/Completed/Overdue |
| [TaskCard](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-800) | `TaskCard` | Pending/Completed/Overdue/Ongoing |
| [CategoryCard](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-890) | `CategoryCard` | Category summary; grouping pending |
| [TaskRow](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-897) | `TaskRow` | Management list row |
| [TimelineItem](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-927) | `TimelineItem` | Task and rail |
| [TaskDetails](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-983) | `TaskDetails` | Edit, Complete/Reopen, Delete |
| [ConfirmationDialog](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-1048) | `ConfirmationDialog` | Task/Category target; destructive confirmation |
| [TaskEditor](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-1335) | `TaskEditor` | Create/Edit/Duplicate |
| [TaskMenu](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-1569) | `TaskMenu` | Context actions |
| [Toast](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-1612) | `Toast` | Success/Error/Info |
| [EmptyState](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-1635) | `EmptyState` | Empty data feedback |
| [CalendarNavigation](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-815) | `CalendarNavigation` | Prev/Today/Next |
| [DatePicker](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-844) | `DatePicker` | Date selection |
| [TimePicker](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-953) | `TimePicker` | Start/due time selection |
| [RecurrenceSelector](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1117) | `RecurrenceSelector` | Draft recurrence settings; spec governs |
| [RecurrenceScopeDialog](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1153) | `RecurrenceScopeDialog` | Allowed scope; spec governs |
| [ReminderSelector](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1180) | `ReminderSelector` | Timed offsets are anchored to start per #27 |
| [SearchInput](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1289) | `SearchInput` | Query |
| [SortControl](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1294) | `SortControl` | Field/direction |
| [FilterPanel](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1299) | `FilterPanel` | Combined filters |
| [TaskDrawer](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1469) | `TaskDrawer` | Inbox/Overdue |
| [NotificationPanel](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1533) | `NotificationPanel` | DEFERRED per #27–28; do not implement in V1 |
| [PasswordInput](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1583) | `PasswordInput` | Password and visibility control |
| [MobileMenuButton](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1588) | `IconButton` | Menu action |
| [Radio](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1616) | `Radio` | Off/On/Disabled |
| [Switch](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1646) | `Switch` | Off/On/Disabled |
| [Tooltip](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1666) | `Tooltip` | Supplemental label |
| [LoadingSkeleton](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1668) | `LoadingSkeleton` | Loading feedback |
| [TaskEditor/Compact](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=28-1683) | `TaskEditor` | expanded=false; same implementation |

## Icon assets
Use the Phosphor regular set; verified local icon components: plus, check, x, dots-three, calendar-blank, clock, caret-down, magnifying-glass, repeat, bell, folder, list, caret-left, caret-right, user-circle, chart-line, warning-circle, chart-bar, flag, caret-up. Prefer a shared Icon wrapper or the appropriate Phosphor component with accessible labels on icon-only buttons. Do not export every icon as an independent custom asset.

## Implementation boundary
48 non-icon component entries, including compact editor and button-size definitions; 20 icon components. These are not 68 distinct React components. Keep display-state computation and server operations separate from visual components. The folder structure, TypeScript/JavaScript choice, data fetching and API contracts are Phase 05 decisions.