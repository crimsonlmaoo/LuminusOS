package org.hzos.shell;

/**
 * HZOS Shell hosted on the OpenXR client's virtual display.
 *
 * <p>{@code com.hzos.flatxr} creates a surface-backed composition layer and a VirtualDisplay, then starts this
 * activity on it, so the same dock + panels are composited into a world-locked XR panel instead of the flat
 * 2D display. The XR shortcut pill is hidden here because the shell is already in XR.
 */
public final class XrShellActivity extends ShellActivity {
}
