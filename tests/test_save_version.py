# Copyright (c) 2026 Shotgun Software Inc.
#
# CONFIDENTIAL AND PROPRIETARY
#
# This work is provided "AS IS" and subject to the Shotgun Pipeline Toolkit
# Source Code License included in this distribution package. See LICENSE.
# By accessing, using, copying or modifying this work you indicate your
# agreement to the Shotgun Pipeline Toolkit Source Code License. All rights
# not expressly granted therein are reserved by Shotgun Software Inc.

"""
Unit tests for the saveas_minimum_version setting.
"""

import importlib
from unittest.mock import patch

from tank_test.tank_test_base import setUpModule  # noqa
from workfiles2_test_base import Workfiles2TestBase
from workfiles2_test_base import tearDownModule  # noqa


class TestSaveAsMinimumVersion(Workfiles2TestBase):
    """
    Tests for the saveas_minimum_version setting.
    """

    def setUp(self):
        super().setUp()

        # The submodules may not have been imported yet, so import them
        # explicitly from the package imported by the test base class.
        package_name = self.tk_multi_workfiles.__name__
        self.work_area = importlib.import_module("{}.work_area".format(package_name))
        self.file_save_form = importlib.import_module(
            "{}.file_save_form".format(package_name)
        )

    def _create_work_area(self, minimum_version):
        """
        Create a WorkArea for the current context with the saveas_minimum_version
        setting overridden.

        :param minimum_version: Value the setting should return.
        :returns: The created WorkArea instance.
        """
        original_get_setting = self.app.get_setting

        def _get_setting(key, default=None):
            if key == "saveas_minimum_version":
                return minimum_version
            return original_get_setting(key, default)

        with patch.object(self.app, "get_setting", side_effect=_get_setting):
            return self.work_area.WorkArea(self.app.context)

    def test_default_setting_value(self):
        """
        The minimum save-as version should default to 1.
        """
        self.assertEqual(self.app.get_setting("saveas_minimum_version"), 1)

    def test_work_area_defaults_to_one(self):
        """
        The work area should default to a minimum save-as version of 1.
        """
        env = self.work_area.WorkArea(self.app.context)
        self.assertEqual(env.save_as_minimum_version, 1)

    def test_work_area_uses_configured_minimum_version(self):
        """
        The work area should pick up the configured minimum save-as version.
        """
        env = self._create_work_area(0)
        self.assertEqual(env.save_as_minimum_version, 0)

    def test_work_area_clamps_negative_minimum_version(self):
        """
        A negative minimum save-as version should be clamped to 0.
        """
        env = self._create_work_area(-3)
        self.assertEqual(env.save_as_minimum_version, 0)

    def test_work_area_falls_back_on_invalid_minimum_version(self):
        """
        An invalid minimum save-as version should fall back to 1.
        """
        for bad_value in (None, "not-a-number"):
            env = self._create_work_area(bad_value)
            self.assertEqual(env.save_as_minimum_version, 1)

    def test_copy_for_user_preserves_minimum_version(self):
        """
        A copied work area should keep the minimum save-as version.
        """
        env = self._create_work_area(0)
        user_env = env.create_copy_for_user(self.francis)
        self.assertEqual(user_env.save_as_minimum_version, 0)

    def test_next_version_with_no_existing_files(self):
        """
        The next version should be the configured minimum when no files exist.
        """
        get_next_version = self.file_save_form._get_next_version
        self.assertEqual(get_next_version([], 1), 1)
        self.assertEqual(get_next_version([], 0), 0)

    def test_next_version_never_reuses_an_existing_version(self):
        """
        The next version should always be higher than any existing version.
        """
        get_next_version = self.file_save_form._get_next_version
        self.assertEqual(get_next_version([0], 0), 1)
        self.assertEqual(get_next_version([0, 1], 0), 2)
        self.assertEqual(get_next_version([1, 2], 0), 3)

    def test_next_version_respects_minimum_version(self):
        """
        The next version should never be lower than the configured minimum.
        """
        get_next_version = self.file_save_form._get_next_version
        self.assertEqual(get_next_version([1, 2], 5), 5)
        self.assertEqual(get_next_version([], 5), 5)
