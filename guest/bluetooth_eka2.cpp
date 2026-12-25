// Nokia HCI v1 on S60 3rd/5th Edition uses the BC02 UART channel.
// This adapter implements only that driver's EUSER imports in Hci.dll.
// The native Bluetooth stack continues to own protocols, pairing and UI.
#include <e32base.h>
#include <e32svr.h>

extern "C" void _E32Dll();

static inline void compilerBarrier()
{
    __asm__ volatile("" ::: "memory");
}

class CBluetoothPort : public CBase
{
public:
    enum TCancelMask
    {
        cancelRead = 1,
        cancelWrite = 2
    };

    enum
    {
        sharedPageBytes = 4096,
        frameCapacity = 1984,
        pollIntervalMicroseconds = 3000
    };

    // The host reads this layout by byte offset in bluetooth_eka2.py.
    struct TSharedMailbox
    {
        char signature[16];
        TUint32 token;
        TUint32 owner;
        volatile TUint32 openToken;
        volatile TUint32 hostBusy;
        volatile TUint32 transmitLength;
        volatile TUint32 receiveLength;
        TUint8 transmitBuffer[frameCapacity];
        TUint8 receiveBuffer[frameCapacity];
    };

    static CBluetoothPort* currentPort()
    {
        return static_cast<CBluetoothPort*>(UserSvr::DllTls(TInt(&_E32Dll)));
    }

    static TInt pollPort(TAny* port)
    {
        static_cast<CBluetoothPort*>(port)->processPendingRequests();
        return 1;
    }

    TInt openChannel(RHandleBase* channel)
    {
        TInt error = sharedChunk.CreateLocal(sharedPageBytes, sharedPageBytes);
        if (error)
        {
            return error;
        }
        mailbox = reinterpret_cast<TSharedMailbox*>(sharedChunk.Base());
        Mem::FillZ(mailbox, sharedPageBytes);
        pollTimer = CPeriodic::New(CActive::EPriorityStandard);
        if (!pollTimer)
        {
            return KErrNoMemory;
        }
        error = UserSvr::DllSetTls(TInt(&_E32Dll), this);
        if (error)
        {
            return error;
        }

        channelHandle = channel;
        Mem::Copy(mailbox->signature, "IFZ.NOKIA.BT.001", 16);
        mailbox->token = User::FastCounter() | 1u;
        mailbox->owner = RThread().Id().Id() ^ (TUint32)this;
        compilerBarrier();
        mailbox->openToken = mailbox->token;
        RDebug::Printf("IFZBT: open");
        return KErrNone;
    }

    ~CBluetoothPort()
    {
        if (currentPort() == this)
        {
            UserSvr::DllFreeTls(TInt(&_E32Dll));
        }
        if (pollTimer)
        {
            pollTimer->Cancel();
        }
        delete pollTimer;
        cancelRequests(cancelRead | cancelWrite);
        if (mailbox)
        {
            mailbox->openToken = 0;
            compilerBarrier();
            for (TInt attempt = 0; attempt < 80 && mailbox->hostBusy; attempt = attempt + 1)
            {
                User::After(1000);
            }
            mailbox->token = 0;
        }
        sharedChunk.Close();
    }

    void cancelRequests(TInt mask)
    {
        if ((mask & cancelRead) && readStatus)
        {
            User::RequestComplete(readStatus, KErrCancel);
        }
        if ((mask & cancelWrite) && writeStatus)
        {
            User::RequestComplete(writeStatus, KErrCancel);
        }
    }

    void processPendingRequests()
    {
        if (writeStatus && !mailbox->transmitLength)
        {
            Mem::Copy(mailbox->transmitBuffer, writeBuffer.Ptr(), writeBuffer.Length());
            compilerBarrier();
            mailbox->transmitLength = writeBuffer.Length();
            User::RequestComplete(writeStatus, KErrNone);
        }

        const TInt frameLength = mailbox->receiveLength;
        if (readStatus && frameLength)
        {
            readIncomingFrame(frameLength);
        }
    }

    void readIncomingFrame(TInt frameLength)
    {
        compilerBarrier();
        TInt error = KErrOverflow;

        // Older phones read the H4+ type, header and payload separately,
        // with a pad byte on odd-sized UART frames. Newer clients ask
        // BC02 for an entire packet in a single descriptor.
        if (!readOffset)
        {
            paddedLength = frameLength;
            if (frameLength > 0 && frameLength < frameCapacity && (frameLength & 1) &&
                requestedBytes == 1)
            {
                mailbox->receiveBuffer[paddedLength] = 0;
                paddedLength = paddedLength + 1;
            }
        }

        const TInt bytesToRead = Min(paddedLength - readOffset, requestedBytes);
        if (frameLength > 0 && frameLength <= frameCapacity && bytesToRead > 0 &&
            bytesToRead <= readBuffer->MaxLength())
        {
            readBuffer->Copy(mailbox->receiveBuffer + readOffset, bytesToRead);
            readOffset = readOffset + bytesToRead;
            error = KErrNone;
        }

        if (error || readOffset == paddedLength)
        {
            readOffset = 0;
            compilerBarrier();
            mailbox->receiveLength = 0;
        }
        User::RequestComplete(readStatus, error);
    }

    void queueRequest(TInt operation, TRequestStatus* status, TAny* descriptor, TInt* length)
    {
        *status = KRequestPending;
        if (operation == 2)
        {
            User::RequestComplete(status, KErrNone);
            return;
        }
        if (!descriptor || (operation != 0 && operation != 1))
        {
            User::RequestComplete(status, KErrNotSupported);
            return;
        }

        if (operation == 0 && !readStatus)
        {
            readStatus = status;
            readBuffer = static_cast<TDes8*>(descriptor);
            if (length && *length > 0)
            {
                requestedBytes = *length;
            }
            else
            {
                requestedBytes = readBuffer->MaxLength();
            }
        }
        else if (operation == 1 && !writeStatus)
        {
            // Only the bytes remain stable while BC02 is busy. Hci.dll can
            // pass a temporary stack descriptor when issuing consecutive writes.
            const TDesC8& data = *static_cast<TDesC8*>(descriptor);
            if (data.Length() <= 0 || data.Length() > frameCapacity)
            {
                User::RequestComplete(status, KErrOverflow);
                return;
            }
            writeBuffer.Copy(data);
            writeStatus = status;
        }
        else
        {
            User::RequestComplete(status, KErrInUse);
            return;
        }

        processPendingRequests();
        if (!pollTimer->IsActive())
        {
            pollTimer->Start(pollIntervalMicroseconds, pollIntervalMicroseconds,
                             TCallBack(pollPort, this));
        }
    }

    RHandleBase* channelHandle;
    RChunk sharedChunk;
    TSharedMailbox* mailbox;
    CPeriodic* pollTimer;
    TRequestStatus* readStatus;
    TRequestStatus* writeStatus;
    TInt requestedBytes;
    TInt readOffset;
    TInt paddedLength;
    TDes8* readBuffer;
    TBuf8<frameCapacity> writeBuffer;
    TBuf8<52> configuration;
};

extern "C"
{
    EXPORT_C TInt IFZBtLoadLogical(const TDesC& name)
    {
        if (name.CompareF(_L("BC02")) == 0)
        {
            return KErrNone;
        }
        return User::LoadLogicalDevice(name);
    }

    EXPORT_C TInt IFZBtLoadPhysical(const TDesC& name)
    {
        if (name.CompareF(_L("BC02_UART1")) == 0)
        {
            return KErrNone;
        }
        return User::LoadPhysicalDevice(name);
    }

    EXPORT_C TInt IFZBtOpen(RHandleBase* channel, const TDesC& name, const TVersion&, TInt,
                            const TDesC*, const TDesC8*, TInt)
    {
        if (name.CompareF(_L("BC02")))
        {
            return KErrNotSupported;
        }
        if (CBluetoothPort::currentPort())
        {
            return KErrInUse;
        }
        CBluetoothPort* port = new CBluetoothPort;
        if (!port)
        {
            return KErrNoMemory;
        }
        TInt error = port->openChannel(channel);
        if (error)
        {
            delete port;
        }
        return error;
    }

    EXPORT_C void IFZBtClose(RHandleBase* channelHandle)
    {
        CBluetoothPort* port = CBluetoothPort::currentPort();
        if (port && port->channelHandle == channelHandle)
        {
            delete port;
        }
        else
        {
            channelHandle->Close();
        }
    }

    EXPORT_C void IFZBtCancel(RHandleBase*, TUint mask)
    {
        CBluetoothPort* port = CBluetoothPort::currentPort();
        if (port)
        {
            port->cancelRequests(mask);
        }
    }

    EXPORT_C TInt IFZBtControlTwo(RHandleBase*, TInt operation, TAny* argument, TAny*)
    {
        CBluetoothPort* port = CBluetoothPort::currentPort();
        if (!port)
        {
            return KErrNotReady;
        }
        if (operation == 3)
        {
            return 1; // Clear to send.
        }
        if (operation == 0 && argument && port->configuration.Length())
        {
            static_cast<TDes8*>(argument)->Copy(port->configuration);
        }
        if (operation == 1 && argument)
        {
            port->configuration.Copy(static_cast<TDesC8*>(argument)->Left(52));
        }
        if (operation == 11 && !argument)
        {
            port->cancelRequests(CBluetoothPort::cancelRead);
        }
        return KErrNone;
    }

    EXPORT_C TInt IFZBtControlOne(RHandleBase* channelHandle, TInt operation, TAny* argument)
    {
        return IFZBtControlTwo(channelHandle, operation, argument, NULL);
    }

    EXPORT_C TInt IFZBtControl(RHandleBase* channelHandle, TInt operation)
    {
        return IFZBtControlTwo(channelHandle, operation, NULL, NULL);
    }

    EXPORT_C void IFZBtRequestTwo(RHandleBase*, TInt operation, TRequestStatus* status,
                                  TAny* descriptor, TInt* length)
    {
        CBluetoothPort* port = CBluetoothPort::currentPort();
        if (port)
        {
            port->queueRequest(operation, status, descriptor, length);
        }
        else
        {
            *status = KRequestPending;
            User::RequestComplete(status, KErrNotReady);
        }
    }

    EXPORT_C void IFZBtRequest(RHandleBase* channelHandle, TInt operation, TRequestStatus* status)
    {
        IFZBtRequestTwo(channelHandle, operation, status, NULL, NULL);
    }
}
