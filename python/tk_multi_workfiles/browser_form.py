# Copyright (c) 2015 Shotgun Software Inc.
#
# CONFIDENTIAL AND PROPRIETARY
#
# This work is provided "AS IS" and subject to the Shotgun Pipeline Toolkit
# Source Code License included in this distribution package. See LICENSE.
# By accessing, using, copying or modifying this work you indicate your
# agreement to the Shotgun Pipeline Toolkit Source Code License. All rights
# not expressly granted therein are reserved by Shotgun Software Inc.

"""
Qt widget where the user can enter name, version and file type in order to save the
current work file.  Also give the user the option to select the file to save from
the list of current work files.
"""

import sgtk
from sgtk.platform.qt import QtCore, QtGui

from .entity_tree.entity_tree_form import EntityTreeForm
from .my_tasks.my_tasks_form import MyTasksForm
from .file_list.file_list_form import FileListForm
from .file_model import FileModel
from .util import value_to_str, get_sg_entity_name_field
from .ui.browser_form import Ui_BrowserForm
from .framework_qtwidgets import Breadcrumb, SGQIcon, shotgun_menus, shotgun_fields

from .file_filters import FileFilters
from .step_list_filter import (
    StepListWidget,
    get_filter_from_filter_list,
    get_saved_step_filter,
)

logger = sgtk.platform.get_logger(__name__)
task_manager = sgtk.platform.import_framework(
    "tk-framework-shotgunutils", "task_manager"
)
shotgun_globals = sgtk.platform.import_framework(
    "tk-framework-shotgunutils", "shotgun_globals"
)


class BrowserForm(QtGui.QWidget):
    """
    Main UI piece holding the various views and the interactions between them.

    'My Tasks', Entities/Tasks and file views are build by calling set_models from
    the provided list of models.
    """

    # This dict provides a lookup of tab names and the values required to
    # display them in the UI. The keys correspond to valid values for the app's
    # file_browser_tabs settings. The search_label key corresponds to the text
    # shown in the search box when that tab is selected. The show_* values are
    # supplied to the method that adds that tab to the UI.
    TAB_INFO = {
        "all": {
            "search_label": "All Files",
            "show_work_files": True,
            "show_publishes": True,
        },
        "working": {
            "search_label": "Work Files",
            "show_work_files": True,
            "show_publishes": False,
        },
        "publishes": {
            "search_label": "Publishes",
            "show_work_files": False,
            "show_publishes": True,
        },
    }

    class _EntityTabBreadcrumb(Breadcrumb):
        def __init__(self, label, tab_index):
            Breadcrumb.__init__(self, label)
            self.tab_index = tab_index

    create_new_task = QtCore.Signal(object, object)  # entity, step
    work_area_changed = QtCore.Signal(object, list)  # entity, breadcrumbs
    breadcrumbs_dropped = QtCore.Signal(list)  # breadcrumbs
    file_selected = QtCore.Signal(object, object)  # file, env
    file_double_clicked = QtCore.Signal(object, object)  # file, env
    file_context_menu_requested = QtCore.Signal(
        object, object, QtCore.QPoint
    )  # file, env, pnt
    entity_type_focus_changed = QtCore.Signal(object)  # entity type
    step_filter_changed = QtCore.Signal(list)  # PTR filter

    task_double_clicked = QtCore.Signal(object)  # My tasks task double clicked

    def __init__(self, parent):
        """
        Construction
        """
        QtGui.QWidget.__init__(self, parent)

        self._enable_show_all_versions = True

        self._show_user_filtering_widget = False
        self._show_check_references_widget = False
        self._file_model = None
        self._my_tasks_form = None
        self._entity_tree_forms = []
        self._file_browser_forms = []
        self._has_item_context_menu = True

        # set up the UI
        self._ui = Ui_BrowserForm()
        self._ui.setupUi(self)

        self._ui.file_browser_tabs.currentChanged.connect(self._on_file_tab_changed)
        self._ui.task_browser_tabs.currentChanged.connect(self._on_task_tab_changed)

        self._file_filters = FileFilters(parent=None)
        self._file_filters.users_changed.connect(self._on_file_filters_users_changed)

        # Build the step filter UI
        self._step_list_widget = StepListWidget(self._ui.step_filter_list_widget)
        self._ui.select_all_step_button.pressed.connect(
            self._step_list_widget.select_all_steps
        )
        self._ui.select_none_step_button.pressed.connect(
            self._step_list_widget.unselect_all_steps
        )
        # Notify it when we change the entity type being displayed
        self.entity_type_focus_changed.connect(
            self._step_list_widget.set_widgets_for_entity_type
        )
        self._step_list_widget.step_filter_changed.connect(self._on_step_filter_changed)

        self._task_manager = None

    def shut_down(self):
        """
        Help the gc by cleaning up as much as possible when this widget is finished with
        """
        if self._task_manager:
            shotgun_globals.unregister_bg_task_manager(self._task_manager)
            self._task_manager.shut_down()
            self._task_manager = None

        signals_blocked = self.blockSignals(True)
        try:
            self._step_list_widget.save_step_filters_if_changed()
            # clean up my tasks form:
            if self._my_tasks_form:
                self._my_tasks_form.shut_down()
                self._my_tasks_form = None

            # clean up entity forms:
            for entity_form in self._entity_tree_forms:
                entity_form.shut_down()
            self._entity_tree_forms = []

            # clean up file forms:
            for file_form in self._file_browser_forms:
                file_form.shut_down()
            self._file_browser_forms = []
            self._file_model = None

            # clean up the file filters:

            self._file_filters = None
        finally:
            self.blockSignals(signals_blocked)

    @property
    def work_files_visible(self):
        """
        Returns if the work files are visible in the current file tab.

        :returns: True if work files are visible in the current file tab, False otherwise.
        """
        file_form = self._ui.file_browser_tabs.currentWidget()
        if not file_form:
            return False
        return file_form.work_files_visible

    @property
    def publishes_visible(self):
        """
        Returns if the publishes are visible in the current file tab.

        :returns: True if publishes are visible in the current file tab, False otherwise.
        """
        file_form = self._ui.file_browser_tabs.currentWidget()
        if not file_form:
            return False
        return file_form.publishes_visible

    @property
    def has_item_context_menu(self):
        """Get or set the property indicating if items in the browser have a context menu to show."""
        return self._has_item_context_menu

    @has_item_context_menu.setter
    def has_item_context_menu(self, value):
        self._has_item_context_menu = value

    def enable_show_all_versions(self, enable):
        """
        Shows or hides the "Show All Versions" checkbox on all file tabs.

        :param enable: If True, the checkboxes will be shown.
        """
        if self._enable_show_all_versions == enable:
            return

        self._enable_show_all_versions = enable
        for ti in range(self._ui.file_browser_tabs.count()):
            widget = self._ui.file_browser_tabs.widget(ti)
            widget.enable_show_all_versions(self._enable_show_all_versions)

    def show_user_filtering_widget(self, is_visible):
        """
        Shows the user filtering widget

        :param is_visible: If True, the user filtering button will be displayed
            if user sandboxing is configured for an entity inside the current selection.
        """
        self._show_user_filtering_widget = is_visible

    def show_check_references_widget(self, is_visible):
        """
        Shows the check references option widget.

        :param is_visible: If True, the check references checkbox will be shown.
        """
        self._show_check_references_widget = is_visible

    def set_models(self, my_tasks_model, entity_models, file_model):
        """
        Sets the models used by browser and create the widgets to display them.

        :param my_tasks_model: Instance of the :class:`MyTaskModel`.
        :param entity_models: List of :class:`ShotgunEntityModel` instances.
        :param file_model: Instance of the file model.
        """
        app = sgtk.platform.current_bundle()
        allow_task_creation = app.get_setting("allow_task_creation")

        if my_tasks_model:
            # create my tasks form:
            self._my_tasks_form = MyTasksForm(
                my_tasks_model, allow_task_creation, parent=self
            )
            self._my_tasks_form.entity_selected.connect(self._on_entity_selected)
            self._my_tasks_form.task_double_clicked.connect(self.task_double_clicked)
            self._ui.task_browser_tabs.addTab(self._my_tasks_form, "My Tasks")
            self._my_tasks_form.create_new_task.connect(self.create_new_task)

            # Task status filter
            self.my_tasks_model = my_tasks_model
            self._extra_filter = None
            try:
                self.populate_task_status_list()
                self._my_tasks_form._ui.task_status_combo.currentTextChanged.connect(
                    self._on_task_status_combo_changed
                )
            except KeyError as e:
                logger.warning("Task Status Filter: Error loading: {}".format(e))
                self._my_tasks_form._ui.task_status_combo.hide()

            # Sorting
            self._sort_setup()

        for caption, step_filter_on, model in entity_models:
            step_entity_filter = None
            if model.represents_tasks:
                # If the model handles Tasks, either directly or from deferred
                # queries, check if we can narrow down the list of Steps we
                # display based on an Entity type. For a model retrieving Tasks
                # directly, the `step_filter_on` setting is used if set. For
                # deferred queries, it is only used if the sub hierarchy sets
                # `use_step_filter_on` to true, otherwise it was already
                # replaced with the Entity type from the primary model. For
                # example if we have "Shot" -> "Tasks", we only display Shot
                # Steps by default.
                step_entity_filter = step_filter_on or model.get_entity_type()

            entity_form = EntityTreeForm(
                model,
                caption,
                allow_task_creation,
                [],
                parent=self,
                step_entity_filter=step_entity_filter,
            )
            entity_form.entity_selected.connect(self._on_entity_selected)
            self._ui.task_browser_tabs.addTab(entity_form, caption)
            entity_form.create_new_task.connect(self.create_new_task)
            self._entity_tree_forms.append(entity_form)

        if file_model:
            # attach file model to the file views:
            self._file_model = file_model
            self._file_model.sandbox_users_found.connect(self._on_sandbox_users_found)
            self._file_model.uses_user_sandboxes.connect(self._on_uses_user_sandboxes)
            self._file_model.set_users(self._file_filters.users)

            # lowercase tabs to display as configured for the app
            tabs_to_display = [t.lower() for t in app.get_setting("file_browser_tabs")]

            tab_count = 0

            # iterate over each configured tab and see if it is valid (in the
            # list of valid tabs)
            for tab in tabs_to_display:
                if tab in self.TAB_INFO:
                    # extract the tab info from the lookup
                    tab_info = self.TAB_INFO[tab]
                    tab_name = tab.title()
                    search_label = tab_info["search_label"]
                    show_work_files = tab_info["show_work_files"]
                    show_publishes = tab_info["show_publishes"]

                    # add the tab
                    self._add_file_list_form(
                        tab_name,
                        search_label,
                        show_work_files=show_work_files,
                        show_publishes=show_publishes,
                    )
                    tab_count += 1
                else:
                    # invalid tab specified. log an error
                    logger.warning(
                        "An invalid tab name was used when configuring the "
                        "workfiles2 app. The tab name '%s' is not one of the "
                        "valid tabs (%s)." % (tab, ", ".join(list(self.TAB_INFO)))
                    )

            # no valid tabs. raise an error
            if tab_count < 1:
                raise sgtk.TankError(
                    "No valid tabs configured for workfiles2. Configured tabs: "
                    "%s. Valid tabs: %s"
                    % (
                        ", ".join(app.get_setting("file_browser_tabs")),
                        ", ".join(list(self.TAB_INFO)),
                    )
                )
        else:
            self._ui.file_browser_tabs.hide()

    def _add_file_list_form(
        self, tab_name, search_label, show_work_files, show_publishes
    ):
        """
        Adds a file tab to the browser.

        :param tab_name: Name of the new tab.
        :param search_label: The text to display in the search box.
        :param show_work_files: True is this tab will show workfiles.
        :param show_publishes: True is this tab will show publishes.
        """
        file_form = FileListForm(
            self,
            search_label,
            self._file_filters,
            show_work_files,
            show_publishes,
            show_item_context_menu=self.has_item_context_menu,
        )
        self._ui.file_browser_tabs.addTab(file_form, tab_name)
        file_form.enable_show_all_versions(self._enable_show_all_versions)
        # Do not show the button by default, it will be revealed when the first
        # sandbox is detected.
        file_form.show_user_filtering_widget(self._show_user_filtering_widget)
        # Only show the option to check references on file open when we are in file open mode
        file_form.show_check_references_on_open_widget(
            self._show_check_references_widget
        )
        file_form.set_model(self._file_model)
        file_form.file_selected.connect(self._on_file_selected)
        file_form.file_double_clicked.connect(self.file_double_clicked)
        file_form.file_context_menu_requested.connect(
            self._on_file_context_menu_requested
        )
        self._file_browser_forms.append(file_form)

    def select_work_area(self, context):
        """
        Selects the item corresponding to the given context in the different my task view
        and different entity views.

        :param context: Context of the item to select in the entity views.
        """
        if not context:
            return

        # Because of lazy loading and deferred queries, make sure the data for
        # this context, and just that, is loaded so we will be able to select
        # the item for the context.
        for tab_i in range(self._ui.task_browser_tabs.count()):
            widget = self._ui.task_browser_tabs.widget(tab_i)
            widget.ensure_data_for_context(context)

        # update the selected entity in the various task/entity trees:
        ctx_entity = context.task or context.step or context.entity
        if not ctx_entity:
            return

        self._update_selected_entity(
            ctx_entity["type"], ctx_entity["id"], skip_current=False
        )

        if self._file_model:
            # now start a new file search based off the entity:
            search_label = ctx_entity.get("name")
            if ctx_entity["type"] == "Task" and context.step:
                search_label = "%s - %s" % (context.step.get("name"), search_label)

            details = FileModel.SearchDetails(search_label)
            details.entity = ctx_entity
            details.is_leaf = True
            self._file_model.set_entity_searches([details])

    def select_file(self, file, context):
        """
        Selects a given file in each file tabs.

        :param file: File to select.
        :param context: Context for the selected file.
        """
        # try to select the file in all file browser tabs:
        for ti in range(self._ui.file_browser_tabs.count()):
            widget = self._ui.file_browser_tabs.widget(ti)
            widget.select_file(file, context)

    def navigate_to(self, breadcrumb_trail):
        """
        Update the current entity view to navigate to a new area.

        :param breadcrumb_trail: Breadcrumb trail.
        """
        if not breadcrumb_trail or not isinstance(
            breadcrumb_trail[0], BrowserForm._EntityTabBreadcrumb
        ):
            return

        # change the entity tabs to the correct index:
        self._ui.task_browser_tabs.setCurrentIndex(breadcrumb_trail[0].tab_index)

        # update the widget navigation:
        self._ui.task_browser_tabs.currentWidget().navigate_to(breadcrumb_trail[1:])

    # ------------------------------------------------------------------------------------------
    # protected methods

    def _on_sandbox_users_found(self, users):
        """
        Called when the list of sandbox users available for a given selection has been updated
        in the model after parsing the context's directories.

        :param users: Array of user entity dictionary.
        """
        app = sgtk.platform.current_bundle()
        app.log_debug(
            "Sandbox users found: %s" % [u["name"].split()[0] for u in users if u]
        )
        self._file_filters.add_users(users)

    def _on_file_filters_users_changed(self, users):
        """
        Called when the user changes the list of users selected in the user filter
        selection widget.

        :param users: Array of user entity dictionary.
        """
        app = sgtk.platform.current_bundle()
        app.log_debug(
            "File filter users: %s" % [u["name"].split()[0] for u in users if u]
        )
        if self._file_model:
            self._file_model.set_users(users)

    def _emit_work_area_changed(self, entity, child_breadcrumb_trail):
        """
        Called when the selection changes in the entity views. Emits the work_area_changed
        signal.

        :param entity: Entity selected.
        :param child_breadbrumb_trail: The list of current breadcrumbs.
        """
        # build breadcrumb trail for the current selection in the UI:
        breadcrumb_trail = []

        # Clear the list of available users for the current selection.
        self._file_filters.clear_available_users()

        tab_index = self._ui.task_browser_tabs.currentIndex()
        tab_label = value_to_str(self._ui.task_browser_tabs.tabText(tab_index))
        breadcrumb_trail.append(BrowserForm._EntityTabBreadcrumb(tab_label, tab_index))

        # append child breadcrumbs:
        breadcrumb_trail.extend(child_breadcrumb_trail)

        self.work_area_changed.emit(entity, breadcrumb_trail)

    def _update_selected_entity(self, entity_type, entity_id, skip_current=True):
        """
        Updates the selected entity in all entity views.

        :param entity_type: Type of the entity selected.
        :param entity_id: Id of the entity selected.
        :param skip_current: Hint to not update the current view.
        """
        current_widget = self._ui.task_browser_tabs.currentWidget()

        # loop through all widgets and update the selection in each one:
        for ti in range(self._ui.task_browser_tabs.count()):
            widget = self._ui.task_browser_tabs.widget(ti)

            if skip_current and widget == current_widget:
                continue

            widget.select_entity(entity_type, entity_id)

    def _on_file_context_menu_requested(self, file, env, pnt):
        """
        Called when the user right-clicks in a file view.

        :param file: File that was under the right-click.
        :param env: WorkArea the file lives in.
        :param pnt: Screen coordinates for the click.
        """
        local_pnt = self.sender().mapTo(self, pnt)
        self.file_context_menu_requested.emit(file, env, local_pnt)

    def _on_entity_selected(self, selection_details, breadcrumb_trail):
        """
        Called when something has been selected in an entity tree view.  From
        this selection, a list of publishes and work files can then be found
        which will be used to populate the main file grid/details view.
        """
        # ignore if the sender isn't the current tab:
        if self._ui.task_browser_tabs.currentWidget() != self.sender():
            return

        selected_entity = self._on_selected_entity_changed(
            selection_details, breadcrumb_trail
        )
        if selected_entity:
            self._update_selected_entity(selected_entity["type"], selected_entity["id"])
        else:
            self._update_selected_entity(None, None)

    def _on_selected_entity_changed(self, selection_details, breadcrumb_trail):
        """
        Called when the selection changes in the My Task tab or one of the entities
        tab.

        :param selection_details: A dictionary describing the current selection, e.g.
            {
                "label": "Car",
                "entity": {
                    "type": "Asset"
                    "id": 1
                },
                "children": [
                    {
                        "label": "Model",
                        "entity": {
                            "type": "Task",
                            "id": 2
                        }
                    },
                    ...
                ]
            }
        :param breadcrumb_trail: List of _EntityTabBreadcrumb objects representing
            the breadcrumb at the top of the browser.

        :returns: An entity dictionary of the element that received a mouse click.
        """
        search_details = []

        primary_entity = None
        if selection_details:
            label = selection_details["label"]
            primary_entity = selection_details["entity"]
            children = selection_details["children"] or []
            primary_search = FileModel.SearchDetails(label)
            primary_search.entity = primary_entity
            search_details.append(primary_search)

            for child_details in children:
                label = child_details["label"]
                entity = child_details["entity"]
                # If dealing with a Task, add a search for it.
                # Otherwise add the entity as a child to the primary search
                # which will be displayed as folders in the UI.
                if entity["type"] != "Task":
                    primary_search.child_entities.append(
                        {"name": label, "entity": entity}
                    )
                else:
                    child_search = FileModel.SearchDetails(label)
                    child_search.entity = entity
                    search_details.append(child_search)

        # Clear the user sandbox button. We'll asynchronously show it back if it
        # is needed as work areas are
        for form in self._file_browser_forms:
            form.enable_user_filtering_widget(False)

        # refresh files:
        if self._file_model:
            self._file_model.set_entity_searches(search_details)

        # emit work-area-changed signal:
        self._emit_work_area_changed(primary_entity or None, breadcrumb_trail)

        return primary_entity

    def _on_uses_user_sandboxes(self, work_area):
        """
        Called when the file finder reports a work area that uses sandboxes.

        :param work_area: WorkArea using a sandbox.
        """
        for form in self._file_browser_forms:
            # Turn the filtering button on if it uses sandboxes.
            if form.work_files_visible and work_area.work_area_contains_user_sandboxes:
                form.enable_user_filtering_widget(True)
            elif (
                form.publishes_visible
                and work_area.publish_area_contains_user_sandboxes
            ):
                form.enable_user_filtering_widget(True)

    def _on_file_selected(self, file, env, selection_mode):
        """ """
        # ignore if the sender isn't the current file tab:
        if self._ui.file_browser_tabs.currentWidget() != self.sender():
            return

        if selection_mode == FileListForm.USER_SELECTED:
            # user changed the selection so try to change the selection in all other
            # file tabs to match:
            for wi in range(self._ui.file_browser_tabs.count()):
                widget = self._ui.file_browser_tabs.widget(wi)
                if widget == self.sender():
                    continue

                # block signals to avoid recursion:
                signals_blocked = widget.blockSignals(True)
                try:
                    widget.select_file(file, env.context if env else None)
                finally:
                    widget.blockSignals(signals_blocked)

        # always emit a file selected signal to allow calling code
        # to react to a visible change in the selection
        self.file_selected.emit(file, env)

    def _on_file_tab_changed(self, idx):
        """
        Called when the active File tab changed.

        :param int idx: Active tab index.
        """
        selected_file = None
        env = None

        form = self._ui.file_browser_tabs.widget(idx)
        if form and isinstance(form, FileListForm):
            # get the selected file from the form:
            selected_file, env = form.selected_file

        # update the selected file:
        self.file_selected.emit(selected_file, env)

    def _on_task_tab_changed(self, idx):
        """
        Called when the active Entity/Task tab changed.

        :param int idx: Active tab index.
        """
        form = self._ui.task_browser_tabs.widget(idx)
        # retrieve the selection from the form and emit a work-area changed signal:
        selection, breadcrumb_trail = form.get_selection()
        self._on_selected_entity_changed(selection, breadcrumb_trail)
        self.entity_type_focus_changed.emit(form.step_entity_filter)

    def _on_step_filter_changed(self, step_list):
        """
        Called when Step filters are changed.

        Emit step_filter_changed with a filter build from the list which will
        trigger a refresh of the file browser.

        :param step_list: A list of Shotgun Step dictionaries.
        """
        self.step_filter_changed.emit(get_filter_from_filter_list(step_list))

    # Task status filter methods
    def populate_task_status_list(self):
        """
        Populate the task status list from the project schema.
        """
        app = sgtk.platform.current_bundle()
        project_id = app.context.project.get("id")
        if project_id:
            logger.debug(
                f"Task Status Filter: getting statuses from project {project_id}"
            )
            project_task_statuses = app.shotgun._sg.schema_field_read(
                "Task", "sg_status_list", {"type": "Project", "id": project_id}
            )["sg_status_list"]["properties"]

            hidden_statuses = project_task_statuses["hidden_values"]["value"]
            all_statuses = project_task_statuses["display_values"]["value"]
            task_status_list = [status for status in all_statuses if status not in hidden_statuses]

        task_status_list.insert(0, "ALL")
        self._my_tasks_form._ui.task_status_combo.addItems(task_status_list)

    def _on_task_status_combo_changed(self, value):
        """
        Called when the task status combo box is changed.

        :param value: The selected value on the combo box.
        """
        if value == "ALL":
            self._extra_filter = None
            self.my_tasks_model.load_and_refresh(
                extra_sorting=[{"field_name": "content", "direction": "asc"}]
            )
        else:
            self._extra_filter = ["sg_status_list", "is", value.lower()]
            self.my_tasks_model.load_and_refresh(
                extra_filter=self._extra_filter,
                extra_sorting=[{"field_name": "content", "direction": "asc"}],
            )

        self.my_tasks_model.data_refreshed.emit(True)

    # Sorting methods
    def _sort_setup(self):
        # Last sort menu item selected, by default sorted by 'Task.content' (name)
        self._current_menu_sort_item = "content"
        self._current_menu_sort_order = "asc"

        # Get a task manager from shotgunutils
        self._task_manager = task_manager.BackgroundTaskManager(
            self, start_processing=True, max_threads=2
        )
        shotgun_globals.register_bg_task_manager(self._task_manager)

        # Build an EntityFieldMenu
        app = sgtk.platform.current_bundle()
        project_id = app.context.project.get("id")

        self._entity_field_menu = shotgun_menus.EntityFieldMenu(
            "Task",
            self,
            bg_task_manager=self._task_manager,
            project_id=project_id,
        )

        # Connect
        self._my_tasks_form.sort_menu_button.clicked.connect(
            lambda: self._entity_field_menu.exec_(QtGui.QCursor.pos())
        )

        # The fields manager is used to query which fields are supported
        # for display. It can also be used to find out which fields are
        # visible to the user and editable by the user. The fields manager
        # needs time to initialize itself. Once that's done, the widgets can
        # begin to be populated.
        fields_manager = shotgun_fields.ShotgunFieldManager(
            self, bg_task_manager=self._task_manager
        )
        fields_manager.initialized.connect(self._field_filters)
        fields_manager.initialize()
        self._sort_menu_actions()

    def _field_filters(self):
        """
        Define a few simple filter methods for use by the menu
        """
        # Attach the filters
        # None of the fields are included, checked, and disabled at startup
        self._entity_field_menu.set_field_filter(lambda field: False)
        self._entity_field_menu.set_checked_filter(lambda field: False)
        self._entity_field_menu.set_disabled_filter(lambda field: False)

    def _sort_menu_actions(self, tab_name="tasks"):
        """
        Populate the sort menu with actions.
        """
        # Get settings from info.yml
        app = sgtk.platform.current_bundle()
        sort_fields = app.get_setting("sort_fields").get(tab_name, [])

        # Create Sort Menu actions
        sort_asc = self._entity_field_menu._get_qaction("ascending", "Ascending")
        sort_desc = self._entity_field_menu._get_qaction("descending", "Descending")
        separator = self._entity_field_menu.addSeparator()
        field_sort_actions = [
            self._entity_field_menu._get_qaction(
                field["field_code"], field["display_name"]
            )
            for field in sort_fields or []
        ]

        # Actions group list ordered
        sort_actions = [sort_asc, sort_desc, separator, *field_sort_actions]

        # By default it sorts in ascending order by Task.content (name)
        sort_asc.setChecked(True)
        # Set the icon to match the default sort order
        self._my_tasks_form.sort_menu_button.setIcon(SGQIcon.sort_asc())

        # Set the default field (Task Name) as checked if it exists
        if field_sort_actions and sort_fields:
            for index, field_sort_action in enumerate(field_sort_actions):
                if sort_fields[index]["field_code"] == "content":
                    field_sort_action.setChecked(True)
                    break

        # Menu sort order actions
        # PySide6 6.7+ passes the checked boolean to triggered callbacks, so
        # accept it first to avoid it overwriting the captured field arguments.
        sort_asc.triggered.connect(
            lambda checked=False: self.load_sort_data(
                "ascending", sort_asc, sort_actions, sort_order="asc"
            )
        )
        sort_desc.triggered.connect(
            lambda checked=False: self.load_sort_data(
                "descending", sort_desc, sort_actions, sort_order="desc"
            )
        )
        # Menu sort field actions
        # default_set = False
        for index, field_sort_action in enumerate(field_sort_actions):
            sort_field = sort_fields[index]
            field_code = sort_field["field_code"]
            field_sort_action.triggered.connect(
                lambda checked=False, fc=field_code, fsa=field_sort_action: self.load_sort_data(
                    fc, fsa, sort_actions
                )
            )

        # Add actions to the entity Menu
        self._entity_field_menu.add_group(sort_actions, "Sort menu")
        # Remove the separator from the list
        sort_actions.remove(separator)

    def load_sort_data(self, field, sort_action, actions_list, sort_order=None):
        """
        Loads the data for MyTasks UI tab according to the selected
        menu sort option.
        :param field: task field string.
        :param sort_action: selected task QAction object.
        :param action_list: Dict of task QAction objects.
        :param sort_order: Selected sort order.
        """

        sort_order = sort_order or self._current_menu_sort_order

        for action in actions_list:
            if action == sort_action:
                sort_action.setChecked(True)
            else:
                if sort_action.data().get("field", None) in ["ascending", "descending"]:
                    # If the current list element is equal to the latest field selected
                    # Check it True
                    if action.data().get("field", None) == self._current_menu_sort_item:
                        sort_action.setChecked(True)
                    else:
                        continue
                else:
                    action.setChecked(False)

        # Last menu field item selected
        field = (
            field
            if not (field in ["ascending", "descending"])
            else self._current_menu_sort_item
        )

        if field:
            self.my_tasks_model.load_and_refresh(
                extra_filter=self._extra_filter,  # Keep the filters from the combo box
                extra_sorting=[{"field_name": field, "direction": sort_order}],
            )
            self.my_tasks_model.data_refreshed.emit(True)

        # Set checked the current sort order in the Menu
        if sort_order == "asc":
            actions_list[0].setChecked(True)
            actions_list[1].setChecked(False)
            self._my_tasks_form.sort_menu_button.setIcon(SGQIcon.sort_asc())
        elif sort_order == "desc":
            actions_list[0].setChecked(False)
            actions_list[1].setChecked(True)
            self._my_tasks_form.sort_menu_button.setIcon(SGQIcon.sort_desc())

        # Save the last menu item selected
        self._current_menu_sort_item = field
        # Save the Last sort item selected
        self._current_menu_sort_order = sort_order
