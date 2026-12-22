"""
Unit tests for make_timelapse.py module.

Tests the timelapse video generation functionality including:
- Time parsing
- Image finding in date ranges
- Video creation with ffmpeg
- CLI main function
- Colors and print utilities
- Deflicker and resolution options
"""

import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import yaml

from raspilapse.video.timelapse import (
    Colors,
    create_video,
    find_images_in_range,
    load_config,
    main,
    parse_time,
    print_info,
    print_section,
    print_subsection,
)


class TestParseTime:
    """Test time string parsing."""

    def test_parse_valid_time(self):
        """Test parsing valid time strings."""
        hour, minute = parse_time("04:00")
        assert hour == 4
        assert minute == 0

        hour, minute = parse_time("23:59")
        assert hour == 23
        assert minute == 59

        hour, minute = parse_time("00:00")
        assert hour == 0
        assert minute == 0

    def test_parse_invalid_format(self):
        """Test parsing invalid time format."""
        # Note: "4:00" is actually valid (Python int() handles it)
        # Test truly invalid formats

        with pytest.raises(ValueError, match="Invalid time format"):
            parse_time("04-00")  # Wrong separator

        with pytest.raises(ValueError, match="Invalid time format"):
            parse_time("invalid")

        with pytest.raises(ValueError, match="Invalid time format"):
            parse_time("25:00:00")  # Too many parts

    def test_parse_invalid_range(self):
        """Test parsing time with invalid hour/minute values."""
        with pytest.raises(ValueError):
            parse_time("24:00")  # Hour out of range

        with pytest.raises(ValueError):
            parse_time("23:60")  # Minute out of range

        with pytest.raises(ValueError):
            parse_time("-01:00")  # Negative hour


class TestFindImagesInRange:
    """Test image finding functionality."""

    @pytest.fixture
    def temp_image_dir(self):
        """Create temporary directory with test images."""
        temp_dir = tempfile.mkdtemp()

        # Create date-organized structure
        date1 = Path(temp_dir) / "2025" / "11" / "05"
        date2 = Path(temp_dir) / "2025" / "11" / "06"
        date1.mkdir(parents=True)
        date2.mkdir(parents=True)

        # Create test images with timestamps
        test_images = [
            # Nov 5, 20:00-23:59
            (date1, "test_2025_11_05_20_00_00.jpg"),
            (date1, "test_2025_11_05_20_30_00.jpg"),
            (date1, "test_2025_11_05_21_00_00.jpg"),
            (date1, "test_2025_11_05_22_00_00.jpg"),
            (date1, "test_2025_11_05_23_00_00.jpg"),
            # Nov 6, 00:00-08:00
            (date2, "test_2025_11_06_00_00_00.jpg"),
            (date2, "test_2025_11_06_04_00_00.jpg"),
            (date2, "test_2025_11_06_08_00_00.jpg"),
            # Outside range
            (date1, "test_2025_11_05_19_59_59.jpg"),  # Before
            (date2, "test_2025_11_06_08_00_01.jpg"),  # After
        ]

        for dir_path, filename in test_images:
            (dir_path / filename).touch()

        yield temp_dir

        # Cleanup
        shutil.rmtree(temp_dir)

    def test_find_images_basic(self, temp_image_dir):
        """Test finding images in basic time range."""
        start = datetime(2025, 11, 5, 20, 0, 0)
        end = datetime(2025, 11, 6, 8, 0, 0)

        images = find_images_in_range(
            temp_image_dir, "test", start, end, organize_by_date=True, date_format="%Y/%m/%d"
        )

        # 7 images: the range is half-open, so the frame exactly at the end
        # instant (08:00:00) belongs to the next window, not to both.
        assert len(images) == 7

        # Check they're sorted
        assert images == sorted(images)

        # Check first and last
        assert "20_00_00" in images[0].name
        assert "04_00_00" in images[-1].name

    def test_find_images_no_results(self, temp_image_dir):
        """Test finding images when none exist in range."""
        start = datetime(2025, 11, 10, 0, 0, 0)
        end = datetime(2025, 11, 11, 0, 0, 0)

        images = find_images_in_range(
            temp_image_dir, "test", start, end, organize_by_date=True, date_format="%Y/%m/%d"
        )

        assert len(images) == 0

    def test_find_images_invalid_directory(self):
        """Test finding images in non-existent directory."""
        start = datetime(2025, 11, 5, 20, 0, 0)
        end = datetime(2025, 11, 6, 8, 0, 0)

        with pytest.raises(ValueError, match="Image directory not found"):
            find_images_in_range("/nonexistent/directory", "test", start, end)

    def test_find_images_single_day(self, temp_image_dir):
        """Test finding images within a single day."""
        start = datetime(2025, 11, 5, 20, 0, 0)
        end = datetime(2025, 11, 5, 23, 0, 0)

        images = find_images_in_range(
            temp_image_dir, "test", start, end, organize_by_date=True, date_format="%Y/%m/%d"
        )

        # 4 images: 20:00, 20:30, 21:00, 22:00. The 23:00 frame sits exactly
        # on the (exclusive) end of the window.
        assert len(images) == 4
        assert all("2025_11_05" in img.name for img in images)


class TestLoadConfig:
    """Test configuration loading."""

    @pytest.fixture
    def temp_config(self):
        """Create temporary config file."""
        config_data = {
            "output": {
                "directory": "/var/www/html/images",
                "project_name": "test_project",
                "organize_by_date": True,
                "date_format": "%Y/%m/%d",
            },
            "video": {
                "directory": "videos",
                "fps": 25,
                "codec": {"name": "libx264", "pixel_format": "yuv420p", "crf": 20},
                "filename_pattern": "{name}_{start_date}_to_{end_date}.mp4",
            },
            "logging": {
                "enabled": True,
                "level": "INFO",
                "log_file": "logs/make_timelapse.log",
                "console": True,
            },
        }

        with tempfile.NamedTemporaryFile(mode="w", suffix=".yml", delete=False) as f:
            yaml.dump(config_data, f)
            temp_file = f.name

        yield temp_file

        os.unlink(temp_file)

    def test_load_valid_config(self, temp_config):
        """Test loading valid configuration file."""
        config = load_config(temp_config)

        assert config["output"]["project_name"] == "test_project"
        assert config["video"]["fps"] == 25
        assert config["video"]["codec"]["name"] == "libx264"

    def test_load_nonexistent_config(self):
        """Test loading non-existent config file."""
        with pytest.raises(FileNotFoundError):
            load_config("/nonexistent/config.yml")


class TestTimelapseIntegration:
    """Integration tests for timelapse generation."""

    def test_datetime_range_calculation(self):
        """Test datetime range calculation logic."""
        # Test case: end time earlier than start time (crosses midnight)
        now = datetime(2025, 11, 6, 10, 0, 0)
        start_time = (4, 0)  # 04:00
        end_time = (4, 0)  # 04:00

        end_datetime = now.replace(hour=end_time[0], minute=end_time[1], second=0, microsecond=0)

        # Since times are equal, should go back to previous day
        if (end_time[0] < start_time[0]) or (
            end_time[0] == start_time[0] and end_time[1] <= start_time[1]
        ):
            start_datetime = (end_datetime - timedelta(days=1)).replace(
                hour=start_time[0], minute=start_time[1]
            )
        else:
            start_datetime = end_datetime.replace(hour=start_time[0], minute=start_time[1])

        # Should be 24 hours apart
        duration = (end_datetime - start_datetime).total_seconds() / 3600
        assert duration == 24.0

    def test_filename_generation(self):
        """Test output filename generation."""
        project_name = "kringelen"
        start_date = datetime(2025, 11, 5, 20, 0, 0)
        end_date = datetime(2025, 11, 6, 8, 0, 0)

        pattern = "{name}_{start_date}_to_{end_date}.mp4"
        filename = pattern.format(
            name=project_name,
            start_date=start_date.strftime("%Y-%m-%d"),
            end_date=end_date.strftime("%Y-%m-%d"),
        )

        assert filename == "kringelen_2025-11-05_to_2025-11-06.mp4"


class TestCreateVideoCodecHandling:
    """Test codec-specific command generation in create_video."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:03d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir)

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_the_frame_rate_is_set_on_the_input_not_the_output(
        self, mock_run, temp_images, temp_output
    ):
        """`-r` after `-i` is an output option, and that changes what it means.

        Against a concat input it becomes a constant-rate *conversion*: the
        demuxer inherits image2's implicit 25 fps, so ffmpeg duplicates or
        drops frames to reach whatever `-r` says. Measured with real files on
        ffmpeg 5.1.9, 50 source images at `-r 30`: 60 encoded frames with `-r`
        after `-i`, 50 with it before. At the configured `video.fps: 25` the
        two rates agree and the bug is invisible, which is why it survived.

        Asserted on position rather than presence: `"-r" in cmd and "30" in
        cmd` passes on the broken command line and the fixed one alike, and
        that is exactly the test this replaces the absence of.

        `-framerate` is not the answer either -- the concat demuxer has no such
        option and ffmpeg exits with "Option framerate not found".
        """
        from raspilapse.video.timelapse import create_video

        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(temp_images, temp_output, fps=30, codec="libx264")

        cmd = mock_run.call_args[0][0]
        assert cmd.count("-r") == 1, "two rates means one of them is a conversion"
        assert cmd.index("-r") < cmd.index("-i"), "-r after -i is an output-side conversion"
        assert cmd[cmd.index("-r") + 1] == "30"
        assert "-framerate" not in cmd, "the concat demuxer has no -framerate option"

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_a_wedged_ffmpeg_is_killed_and_reported(self, mock_run, temp_images, temp_output):
        """Past the 3h cap ffmpeg is wedged, not slow -- the measured 4K day
        is ~25 minutes. An unbounded wait here sat inside a Type=oneshot unit
        whose next timer merged into the stuck job: no video ever again,
        nothing marked failed."""
        import subprocess as _subprocess

        from raspilapse.video.timelapse import create_video

        mock_run.side_effect = _subprocess.TimeoutExpired(cmd="ffmpeg", timeout=3 * 3600)

        assert create_video(temp_images, temp_output, fps=25, codec="libx264") is False

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_libx264_uses_crf_preset_threads(self, mock_run, temp_images, temp_output):
        """Test that libx264 codec uses CRF, preset, and threads."""
        from raspilapse.video.timelapse import create_video

        mock_run.return_value = Mock(returncode=0)
        # Create a fake output file so stat() works
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            fps=25,
            codec="libx264",
            pixel_format="yuv420p",
            crf=23,
            preset="ultrafast",
            threads=2,
            bitrate="10M",
        )

        # Verify ffmpeg was called
        assert mock_run.called
        cmd = mock_run.call_args[0][0]

        # Check libx264 specific options
        assert "-preset" in cmd
        assert "ultrafast" in cmd
        assert "-threads" in cmd
        assert "2" in cmd
        assert "-crf" in cmd
        assert "23" in cmd
        # Should NOT have bitrate for libx264
        assert "-b:v" not in cmd

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_h264_v4l2m2m_uses_bitrate(self, mock_run, temp_images, temp_output):
        """Test that h264_v4l2m2m hardware encoder uses bitrate instead of CRF."""
        from raspilapse.video.timelapse import create_video

        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            fps=25,
            codec="h264_v4l2m2m",
            pixel_format="yuv420p",
            crf=23,
            preset="ultrafast",
            threads=2,
            bitrate="10M",
            # The Pi's V4L2 encoder cannot go above this, so a hardware-codec
            # call without a resolution is rejected before ffmpeg is reached.
            # Asking for the bitrate branch means asking for a size it can do.
            resolution=(1920, 1080),
        )

        assert mock_run.called
        cmd = mock_run.call_args[0][0]

        # Check hardware encoder specific options
        assert "-b:v" in cmd
        assert "10M" in cmd
        # Should NOT have CRF/preset/threads for hardware encoder
        assert "-crf" not in cmd
        assert "-preset" not in cmd
        assert "-threads" not in cmd

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_h264_omx_uses_bitrate(self, mock_run, temp_images, temp_output):
        """Test that h264_omx hardware encoder uses bitrate instead of CRF."""
        from raspilapse.video.timelapse import create_video

        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            fps=25,
            codec="h264_omx",
            pixel_format="yuv420p",
            crf=23,
            preset="ultrafast",
            threads=2,
            bitrate="15M",
            # The Pi's V4L2 encoder cannot go above this, so a hardware-codec
            # call without a resolution is rejected before ffmpeg is reached.
            # Asking for the bitrate branch means asking for a size it can do.
            resolution=(1920, 1080),
        )

        assert mock_run.called
        cmd = mock_run.call_args[0][0]

        # Check hardware encoder specific options
        assert "-b:v" in cmd
        assert "15M" in cmd
        # Should NOT have CRF for hardware encoder
        assert "-crf" not in cmd

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_a_hardware_codec_at_source_resolution_is_refused(
        self, mock_run, temp_images, temp_output
    ):
        """The Pi's V4L2 encoder stops at 1080p, and nothing sets a resolution
        by default -- so setting video.codec.name to h264_v4l2m2m used to turn
        the 05:00 job into a nightly 'can't configure encoder' failure."""
        from raspilapse.video.timelapse import create_video

        result = create_video(
            temp_images, temp_output, codec="h264_v4l2m2m", bitrate="10M", resolution=None
        )

        assert result is False
        assert not mock_run.called, "ffmpeg should not be reached"

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_a_hardware_codec_above_1080p_is_refused(self, mock_run, temp_images, temp_output):
        from raspilapse.video.timelapse import create_video

        # Verified on this hardware: 1440p fails the same way 4K does.
        assert (
            create_video(temp_images, temp_output, codec="h264_v4l2m2m", resolution=(2560, 1440))
            is False
        )
        assert not mock_run.called

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_libx264_is_not_subject_to_the_hardware_limit(self, mock_run, temp_images, temp_output):
        from raspilapse.video.timelapse import create_video

        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(temp_images, temp_output, codec="libx264", resolution=None)

        assert mock_run.called

    def test_create_video_empty_list(self, temp_output):
        """Test create_video with empty image list."""
        from raspilapse.video.timelapse import create_video

        result = create_video([], temp_output)
        assert result is False


class TestVideoDirectoryOrganization:
    """Test video output directory organization by date."""

    def test_video_path_with_date_organization(self):
        """Test that video path includes date subdirectory when organize_by_date is True."""
        from datetime import datetime
        from pathlib import Path

        video_base_dir = "/videos"
        video_organize_by_date = True
        video_date_format = "%Y/%m"
        end_datetime = datetime(2025, 11, 15, 10, 0, 0)

        video_path = Path(video_base_dir)
        if video_organize_by_date:
            date_subdir = end_datetime.strftime(video_date_format)
            video_path = video_path / date_subdir

        assert str(video_path) == "/videos/2025/11"

    def test_video_path_without_date_organization(self):
        """Test that video path is base directory when organize_by_date is False."""
        from pathlib import Path

        video_base_dir = "/videos"
        video_organize_by_date = False

        video_path = Path(video_base_dir)
        if video_organize_by_date:
            video_path = video_path / "2025/11"

        assert str(video_path) == "/videos"

    def test_video_date_format_variations(self):
        """Test different date format patterns."""
        from datetime import datetime

        end_datetime = datetime(2025, 12, 25, 10, 0, 0)

        # Test %Y/%m format
        date_subdir = end_datetime.strftime("%Y/%m")
        assert date_subdir == "2025/12"

        # Test %Y-%m-%d format
        date_subdir = end_datetime.strftime("%Y-%m-%d")
        assert date_subdir == "2025-12-25"

        # Test %Y format (year only)
        date_subdir = end_datetime.strftime("%Y")
        assert date_subdir == "2025"


class TestColors:
    """Test Colors ANSI color class."""

    def test_color_constants(self):
        """Test color constants are defined."""
        assert Colors.HEADER == "\033[95m"
        assert Colors.BLUE == "\033[94m"
        assert Colors.CYAN == "\033[96m"
        assert Colors.GREEN == "\033[92m"
        assert Colors.YELLOW == "\033[93m"
        assert Colors.RED == "\033[91m"
        assert Colors.BOLD == "\033[1m"
        assert Colors.END == "\033[0m"

    def test_header_method(self):
        """Test header static method."""
        result = Colors.header("Test")
        assert Colors.BOLD in result
        assert Colors.CYAN in result
        assert "Test" in result
        assert Colors.END in result

    def test_success_method(self):
        """Test success static method."""
        result = Colors.success("Success")
        assert Colors.GREEN in result
        assert "Success" in result

    def test_error_method(self):
        """Test error static method."""
        result = Colors.error("Error")
        assert Colors.RED in result
        assert "Error" in result

    def test_warning_method(self):
        """Test warning static method."""
        result = Colors.warning("Warning")
        assert Colors.YELLOW in result
        assert "Warning" in result

    def test_info_method(self):
        """Test info static method."""
        result = Colors.info("Info")
        assert Colors.BLUE in result
        assert "Info" in result

    def test_bold_method(self):
        """Test bold static method."""
        result = Colors.bold("Bold")
        assert Colors.BOLD in result
        assert "Bold" in result


class TestPrintFunctions:
    """Test print helper functions."""

    def test_print_section(self, capsys):
        """Test print_section outputs section header."""
        print_section("Test Section")
        captured = capsys.readouterr()
        assert "Test Section" in captured.out
        assert "═" in captured.out

    def test_print_subsection(self, capsys):
        """Test print_subsection outputs subsection header."""
        print_subsection("Test Subsection")
        captured = capsys.readouterr()
        assert "Test Subsection" in captured.out
        assert "─" in captured.out

    def test_print_info(self, capsys):
        """Test print_info outputs label and value."""
        print_info("Label", "Value")
        captured = capsys.readouterr()
        assert "Label:" in captured.out
        assert "Value" in captured.out


class TestDeflickerOptions:
    """Test deflicker filter options."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:03d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir)

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_deflicker_enabled(self, mock_run, temp_images, temp_output):
        """Test deflicker filter is applied when enabled."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            deflicker=True,
            deflicker_size=10,
        )

        cmd = mock_run.call_args[0][0]
        assert "-vf" in cmd
        vf_index = cmd.index("-vf")
        filter_string = cmd[vf_index + 1]
        assert "deflicker" in filter_string
        assert "size=10" in filter_string

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_deflicker_disabled(self, mock_run, temp_images, temp_output):
        """Test no deflicker filter when disabled."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            deflicker=False,
        )

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        assert "deflicker" not in cmd_str

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_deflicker_custom_size(self, mock_run, temp_images, temp_output):
        """Test custom deflicker size."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            deflicker=True,
            deflicker_size=20,
        )

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        assert "size=20" in cmd_str

    def test_deflicker_invalid_size(self, temp_images, temp_output):
        """Test that invalid deflicker_size raises ValueError."""
        with pytest.raises(ValueError, match="deflicker_size must be positive"):
            create_video(
                temp_images,
                temp_output,
                deflicker=True,
                deflicker_size=0,
            )

        with pytest.raises(ValueError, match="deflicker_size must be positive"):
            create_video(
                temp_images,
                temp_output,
                deflicker=True,
                deflicker_size=-5,
            )


class TestResolutionScalingBasics:
    """Test video resolution scaling."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:03d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir)

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_resolution_scaling(self, mock_run, temp_images, temp_output):
        """Test resolution scaling filter is applied."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            resolution=(1920, 1080),
            deflicker=False,
        )

        cmd = mock_run.call_args[0][0]
        assert "-vf" in cmd
        vf_index = cmd.index("-vf")
        filter_string = cmd[vf_index + 1]
        assert "scale=1920:1080" in filter_string

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_no_resolution_scaling(self, mock_run, temp_images, temp_output):
        """Test no scaling filter when resolution is None."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            resolution=None,
            deflicker=False,
        )

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        assert "scale=" not in cmd_str

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_resolution_and_deflicker_combined(self, mock_run, temp_images, temp_output):
        """Test resolution and deflicker filters are combined."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(
            temp_images,
            temp_output,
            resolution=(1280, 720),
            deflicker=True,
            deflicker_size=15,
        )

        cmd = mock_run.call_args[0][0]
        assert "-vf" in cmd
        vf_index = cmd.index("-vf")
        filter_string = cmd[vf_index + 1]
        # Both filters should be in the chain
        assert "scale=1280:720" in filter_string
        assert "deflicker" in filter_string
        # Filters should be comma-separated
        assert "," in filter_string


class TestCreateVideoErrorHandling:
    """Test error handling in create_video."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:03d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir)

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_ffmpeg_failure(self, mock_run, temp_images, temp_output):
        """Test handling of ffmpeg failure."""
        mock_run.return_value = Mock(returncode=1)

        result = create_video(temp_images, temp_output)

        assert result is False

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_ffmpeg_success(self, mock_run, temp_images, temp_output):
        """Test handling of ffmpeg success."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        result = create_video(temp_images, temp_output)

        assert result is True

    def test_create_video_with_logger(self, temp_images, temp_output):
        """Test create_video with logger."""
        import logging

        logger = logging.getLogger("test")

        with patch("raspilapse.video.timelapse.subprocess.run") as mock_run:
            mock_run.return_value = Mock(returncode=0)
            temp_output.touch()

            with patch.object(logger, "info") as mock_info:
                create_video(temp_images, temp_output, logger=logger)

            assert mock_info.called


class TestMainCLI:
    """Test main CLI function."""

    def test_main_help(self, monkeypatch, capsys):
        """Test main with --help flag."""
        monkeypatch.setattr("sys.argv", ["make_timelapse.py", "--help"])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 0

    def test_main_missing_config(self, monkeypatch, capsys):
        """Test main with missing config file."""
        monkeypatch.setattr(
            "sys.argv",
            ["make_timelapse.py", "-c", "/nonexistent/config.yml"],
        )

        result = main()
        assert result == 1

        captured = capsys.readouterr()
        assert "Config file not found" in captured.out

    def test_main_invalid_start_time(self, monkeypatch, capsys):
        """Test main with invalid start time format."""
        # Create a valid config first
        temp_dir = tempfile.mkdtemp()
        try:
            config_file = Path(temp_dir) / "config.yml"
            config_data = {
                "output": {
                    "directory": str(temp_dir),
                    "project_name": "test",
                },
                "video": {
                    "directory": str(temp_dir),
                    "fps": 25,
                    "codec": {"name": "libx264"},
                },
                "logging": {"enabled": False},
            }
            with open(config_file, "w") as f:
                yaml.dump(config_data, f)

            monkeypatch.setattr(
                "sys.argv",
                ["make_timelapse.py", "-c", str(config_file), "--start", "invalid"],
            )

            result = main()
            assert result == 1
        finally:
            shutil.rmtree(temp_dir)

    def test_main_invalid_end_time(self, monkeypatch, capsys):
        """Test main with invalid end time format."""
        temp_dir = tempfile.mkdtemp()
        try:
            config_file = Path(temp_dir) / "config.yml"
            config_data = {
                "output": {
                    "directory": str(temp_dir),
                    "project_name": "test",
                },
                "video": {
                    "directory": str(temp_dir),
                    "fps": 25,
                    "codec": {"name": "libx264"},
                },
                "logging": {"enabled": False},
            }
            with open(config_file, "w") as f:
                yaml.dump(config_data, f)

            monkeypatch.setattr(
                "sys.argv",
                ["make_timelapse.py", "-c", str(config_file), "--end", "25:00"],
            )

            result = main()
            assert result == 1
        finally:
            shutil.rmtree(temp_dir)

    def test_main_invalid_date_format(self, monkeypatch, capsys):
        """Test main with invalid date format."""
        temp_dir = tempfile.mkdtemp()
        try:
            config_file = Path(temp_dir) / "config.yml"
            config_data = {
                "output": {
                    "directory": str(temp_dir),
                    "project_name": "test",
                },
                "video": {
                    "directory": str(temp_dir),
                    "fps": 25,
                    "codec": {"name": "libx264"},
                },
                "logging": {"enabled": False},
            }
            with open(config_file, "w") as f:
                yaml.dump(config_data, f)

            monkeypatch.setattr(
                "sys.argv",
                ["make_timelapse.py", "-c", str(config_file), "--start-date", "invalid-date"],
            )

            result = main()
            assert result == 1
        finally:
            shutil.rmtree(temp_dir)


class TestFastStartFlag:
    """Test ffmpeg faststart flag for web streaming."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:03d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir)

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_faststart_flag_present(self, mock_run, temp_images, temp_output):
        """Test that faststart flag is included for web streaming."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(temp_images, temp_output)

        cmd = mock_run.call_args[0][0]
        assert "-movflags" in cmd
        movflags_index = cmd.index("-movflags")
        assert "+faststart" in cmd[movflags_index + 1]


class TestKeogramFilenameExtension:
    """Test keogram filename extension handling."""

    def test_keogram_output_extension_correction(self):
        """Test that keogram output gets .jpg extension when using --output with wrong extension."""
        # This tests the logic that ensures keogram files always have .jpg extension
        # when a custom --output is provided (e.g., --output video.mp4)
        custom_output = Path("video.mp4")
        if custom_output.suffix.lower() != ".jpg":
            custom_output = custom_output.with_suffix(".jpg")
        assert custom_output.name == "video.jpg"

    def test_keogram_output_preserves_jpg(self):
        """Test that .jpg extension is preserved when already correct."""
        custom_output = Path("keogram.jpg")
        if custom_output.suffix.lower() != ".jpg":
            custom_output = custom_output.with_suffix(".jpg")
        assert custom_output.name == "keogram.jpg"

    def test_keogram_output_handles_jpeg(self):
        """Test that .jpeg is converted to .jpg for consistency."""
        custom_output = Path("keogram.jpeg")
        if custom_output.suffix.lower() != ".jpg":
            custom_output = custom_output.with_suffix(".jpg")
        assert custom_output.name == "keogram.jpg"


class TestFFmpegErrorHandling:
    """Test FFmpeg error handling in video creation."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:04d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir, ignore_errors=True)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir, ignore_errors=True)

    @patch("subprocess.run")
    def test_ffmpeg_non_zero_returncode(self, mock_run, temp_images, temp_output):
        """Test handling when FFmpeg returns non-zero exit code."""
        mock_run.return_value = Mock(returncode=1, stderr="FFmpeg error")

        result = create_video(temp_images, temp_output)

        # Should return False on FFmpeg failure
        assert result is False

    @patch("subprocess.run")
    def test_ffmpeg_subprocess_exception(self, mock_run, temp_images, temp_output):
        """Test handling when subprocess raises an exception."""
        mock_run.side_effect = RuntimeError("Subprocess failed")

        # The function lets exceptions propagate rather than swallowing them
        with pytest.raises(RuntimeError, match="Subprocess failed"):
            create_video(temp_images, temp_output)

    @patch("subprocess.run")
    def test_ffmpeg_file_not_found(self, mock_run, temp_images, temp_output):
        """Test handling when FFmpeg is not installed."""
        mock_run.side_effect = FileNotFoundError("ffmpeg not found")

        # The function lets exceptions propagate
        with pytest.raises(FileNotFoundError):
            create_video(temp_images, temp_output)


class TestParseTimeEdgeCases:
    """Test time parsing edge cases."""

    def test_parse_time_single_digit_hour(self):
        """Test parsing single-digit hour."""
        result = parse_time("4:00")
        assert result == (4, 0)

    def test_parse_time_midnight(self):
        """Test parsing midnight."""
        result = parse_time("00:00")
        assert result == (0, 0)

    def test_parse_time_end_of_day(self):
        """Test parsing 23:59."""
        result = parse_time("23:59")
        assert result == (23, 59)

    def test_parse_time_invalid_format(self):
        """Test parsing invalid time format."""
        with pytest.raises(ValueError):
            parse_time("invalid")

    def test_parse_time_out_of_range_hour(self):
        """Test parsing hour out of range."""
        with pytest.raises(ValueError):
            parse_time("25:00")

    def test_parse_time_out_of_range_minute(self):
        """Test parsing minute out of range."""
        with pytest.raises(ValueError):
            parse_time("12:60")


class TestFindImagesEdgeCases:
    """Test image finding edge cases."""

    def test_find_images_empty_directory(self, tmp_path):
        """Test finding images in empty directory."""
        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()

        now = datetime.now()
        result = find_images_in_range(
            str(empty_dir),
            "test",
            now,
            now,
        )

        assert result == []

    def test_find_images_no_matching_pattern(self, tmp_path):
        """Test finding images with no matching pattern."""
        img_dir = tmp_path / "images"
        img_dir.mkdir()

        # Create image with wrong pattern
        (img_dir / "wrong_pattern_001.jpg").touch()

        now = datetime.now()
        result = find_images_in_range(
            str(img_dir),
            "test",
            now,
            now,
        )

        assert result == []

    def test_find_images_malformed_filename(self, tmp_path):
        """Test finding images handles malformed filenames gracefully."""
        img_dir = tmp_path / "images"
        img_dir.mkdir()

        # Create files with malformed names that might trip up the parser
        (img_dir / "test_malformed.jpg").touch()
        (img_dir / "test_.jpg").touch()
        (img_dir / ".jpg").touch()

        now = datetime.now()
        # Should not crash
        result = find_images_in_range(
            str(img_dir),
            "test",
            now,
            now,
        )

        # Result should be empty or contain only valid matches
        assert isinstance(result, list)


class TestVideoEncoderSelection:
    """Test video encoder selection."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:04d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir, ignore_errors=True)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir, ignore_errors=True)

    @patch("subprocess.run")
    def test_default_encoder_h264(self, mock_run, temp_images, temp_output):
        """Test that default encoder is h264."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(temp_images, temp_output)

        cmd = mock_run.call_args[0][0]
        # Should use libx264 by default
        assert "libx264" in cmd or "h264" in " ".join(cmd).lower()

    @patch("subprocess.run")
    def test_encoder_with_crf_setting(self, mock_run, temp_images, temp_output):
        """Test that CRF setting is passed to FFmpeg."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(temp_images, temp_output, crf=18)

        cmd = mock_run.call_args[0][0]
        assert "-crf" in cmd
        crf_index = cmd.index("-crf")
        assert cmd[crf_index + 1] == "18"


class TestResolutionScaling:
    """Test resolution scaling options."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:04d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir, ignore_errors=True)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir, ignore_errors=True)

    @patch("subprocess.run")
    def test_resolution_scaling_applied(self, mock_run, temp_images, temp_output):
        """Test that resolution scaling is applied when specified."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        # Resolution is a tuple (width, height)
        create_video(temp_images, temp_output, resolution=(1920, 1080))

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(str(c) for c in cmd)
        # Should contain scale filter or resolution in command
        assert "scale" in cmd_str or "1920" in cmd_str


class TestDeflickerFilter:
    """Test deflicker filter options."""

    @pytest.fixture
    def temp_images(self):
        """Create temporary test images."""
        temp_dir = tempfile.mkdtemp()
        images = []
        for i in range(3):
            img_path = Path(temp_dir) / f"test_{i:04d}.jpg"
            img_path.touch()
            images.append(img_path)
        yield images
        shutil.rmtree(temp_dir, ignore_errors=True)

    @pytest.fixture
    def temp_output(self):
        """Create temporary output path."""
        temp_dir = tempfile.mkdtemp()
        output = Path(temp_dir) / "test_output.mp4"
        yield output
        shutil.rmtree(temp_dir, ignore_errors=True)

    @patch("subprocess.run")
    def test_deflicker_disabled(self, mock_run, temp_images, temp_output):
        """Test video creation without deflicker."""
        mock_run.return_value = Mock(returncode=0)
        temp_output.touch()

        create_video(temp_images, temp_output, deflicker=False)

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        # Should not contain deflicker filter
        assert "deflicker" not in cmd_str


def _ffmpeg_reads_jxl():
    """Whether this machine can render JPEG XL frames at all."""
    if shutil.which("ffmpeg") is None:
        return False
    listed = subprocess.run(["ffmpeg", "-hide_banner", "-decoders"], capture_output=True, text=True)
    return "jpegxl" in listed.stdout


class TestMixedFormats:
    """A day that changed output.format holds frames of two formats.

    One concat input opens one decoder, for its first file. Given both formats
    it dropped every frame after the change and still exited 0, so half a day
    went missing from a video that reported success.
    """

    @patch("raspilapse.video.timelapse.subprocess.run")
    def test_each_run_of_one_format_is_its_own_input(self, mock_run, tmp_path):
        lists = []

        def record(cmd, **kwargs):
            for flag, value in zip(cmd, cmd[1:]):
                if flag == "-i":
                    lists.append(Path(value))
            contents.extend(p.read_text() for p in lists)
            return Mock(returncode=0)

        contents = []
        mock_run.side_effect = record
        output = tmp_path / "out.mp4"
        output.touch()
        frames = [tmp_path / name for name in ("a.jpg", "b.jpg", "c.jxl", "d.jxl")]

        assert create_video(frames, output, fps=30, deflicker=True, deflicker_size=7)

        cmd = mock_run.call_args[0][0]
        assert [c.count("file '") for c in contents] == [2, 2]
        assert "a.jpg" in contents[0] and "d.jxl" in contents[1]
        assert cmd.count("-r") == 2, "every input is read at the configured rate"
        assert "-vf" not in cmd, "ffmpeg refuses -vf beside -filter_complex"
        graph = cmd[cmd.index("-filter_complex") + 1]
        assert "concat=n=2" in graph
        assert graph.index("concat=n=2") < graph.index("deflicker=mode=pm:size=7")
        assert not any(p.exists() for p in lists), "the list files are cleaned up"

    @pytest.mark.skipif(not _ffmpeg_reads_jxl(), reason="needs an ffmpeg with libjxl")
    @pytest.mark.parametrize("order", [("jpeg", "jxl"), ("jxl", "jpeg"), ("jpeg", "jxl", "jpeg")])
    def test_every_frame_reaches_the_video_in_order(self, tmp_path, order):
        """Really encoded and decoded again: grey steps, brighter every frame."""
        pytest.importorskip("pillow_jxl")
        from PIL import Image

        from raspilapse.codecs import CODECS

        frames, levels = [], []
        for name in order:
            for _ in range(4):
                level = 40 + 12 * len(frames)
                codec = CODECS[name]()
                path = tmp_path / f"cam_{len(frames):02d}{codec.suffix}"
                codec.save(Image.new("RGB", (64, 48), (level,) * 3), str(path))
                frames.append(path)
                levels.append(level)
        output = tmp_path / "out.mp4"

        assert create_video(frames, output, deflicker=False)

        raw = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(output),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout
        size = 64 * 48 * 3
        seen = [raw[i + size // 2] for i in range(0, len(raw), size)]
        assert seen == pytest.approx(
            levels, abs=4
        ), "a frame is missing, moved or off in brightness"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
