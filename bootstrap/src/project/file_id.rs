//! Identity of a regular file opened by the project loader.
use std::{fs::File, io};

#[cfg(unix)]
pub(crate) fn file_id(file: &File) -> io::Result<(u64, u128)> {
    use std::os::unix::fs::MetadataExt;
    let metadata = file.metadata()?;
    Ok((metadata.dev(), u128::from(metadata.ino())))
}

#[cfg(windows)]
pub(crate) fn file_id(file: &File) -> io::Result<(u64, u128)> {
    use std::{ffi::c_void, mem::MaybeUninit, os::windows::io::AsRawHandle};

    #[repr(C)]
    struct FileIdInfo {
        volume_serial: u64,
        file_id: [u8; 16],
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetFileInformationByHandleEx(
            file: *mut c_void,
            kind: i32,
            info: *mut c_void,
            size: u32,
        ) -> i32;
    }

    const FILE_ID_INFO: i32 = 18;
    let mut info = MaybeUninit::<FileIdInfo>::uninit();
    // SAFETY: the borrowed File supplies a valid handle and the buffer has the
    // FILE_ID_INFO layout and size required by the FileIdInfo query.
    let success = unsafe {
        GetFileInformationByHandleEx(
            file.as_raw_handle(),
            FILE_ID_INFO,
            info.as_mut_ptr().cast(),
            size_of::<FileIdInfo>() as u32,
        )
    };
    if success == 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: successful GetFileInformationByHandleEx initializes the buffer.
    let info = unsafe { info.assume_init() };
    Ok((info.volume_serial, u128::from_le_bytes(info.file_id)))
}

#[cfg(not(any(unix, windows)))]
pub(crate) fn file_id(_: &File) -> io::Result<(u64, u128)> {
    Err(io::Error::new(io::ErrorKind::Unsupported, "file identity"))
}
