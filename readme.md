To make easier my simple video editing workflow which consists of trimming unwanted sequences and joining video segments, without any recoding, I asked Google Gemini to write some Python scripts that can be called inside Total Commander by a key combination, like Ctrl+F1, to launch for example AVIDemux and to pass it the selected files as append, followed by saving the resulting video.  
For certain XAVC videos made by Sony camcorders there's a script that launches only the trimmer or only the joiner from Sony Play Memories Home instead of the entire interface. Please note that for now Sony script works only for 4K 25fps videos. I still have to dump the XML files that PMB use to launch the trimmer/combiner for 1080p 50fps and 100fps videos.   
There's also a FFMPEG joiner script that mimics the MKV Merge interface.  
See usercmd.ini to know how to define the commands in Total Commander.  
All credits go to Google Gemini for coding these tools.
